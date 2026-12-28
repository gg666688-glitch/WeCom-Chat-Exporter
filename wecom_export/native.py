"""Restricted native UI operations: record windows, Copy, and Save As only."""
from __future__ import annotations

import ctypes
import hashlib
import re
import time
from pathlib import Path

import win32api
import win32clipboard as clip
import win32con
import win32gui
import win32process
from PIL import ImageOps
from pywinauto import Desktop, mouse

from .probe import process_path, windows
from .archive import safe_name


class Cancelled(Exception):
    pass


def records():
    return [w for w in windows() if w["class"] == "ForwardMessageWnd"]


def is_record(hwnd):
    return (win32gui.IsWindow(hwnd) and win32gui.GetClassName(hwnd) == "ForwardMessageWnd"
            and Path(process_path(hwnd)).name.lower() == "wxwork.exe")


def foreground_record():
    hwnd = win32gui.GetForegroundWindow()
    if not is_record(hwnd):
        raise RuntimeError("请先将企业微信“转发消息详情”置于前台，再按 Ctrl+Alt+E。")
    return hwnd


def compact(value):
    return re.sub(r"\s+", "", value).replace("：", ":").replace("／", "/")


class ClipboardLease:
    """Restore supported formats only if nobody has replaced our last copy."""
    def __init__(self):
        self.saved = []
        self.last_sequence = None
        clip.OpenClipboard()
        try:
            fmt = 0
            while True:
                fmt = clip.EnumClipboardFormats(fmt)
                if not fmt:
                    break
                try:
                    name = clip.GetClipboardFormatName(fmt)
                except Exception:
                    name = ""
                if fmt not in (13, 15, 8, 17) and name not in ("HTML Format", "Rich Text Format"):
                    continue
                try:
                    value = clip.GetClipboardData(fmt)
                    if isinstance(value, (bytes, str, tuple)):
                        self.saved.append((fmt, value))
                except Exception:
                    pass
        finally:
            clip.CloseClipboard()

    def read_changed(self, before, timeout=2):
        until = time.monotonic() + timeout
        while clip.GetClipboardSequenceNumber() == before:
            if time.monotonic() >= until:
                raise RuntimeError("原生复制后剪贴板未更新，未采用旧内容")
            time.sleep(.05)
        owner = clip.GetClipboardOwner()
        if owner and Path(process_path(owner)).name.lower() != "wxwork.exe":
            raise RuntimeError("剪贴板被其他应用更改，已停止以防内容错配")
        result = {"text": "", "paths": [], "formats": []}
        for _ in range(15):
            try:
                clip.OpenClipboard()
                break
            except Exception:
                time.sleep(.05)
        else:
            raise RuntimeError("剪贴板被占用")
        try:
            if clip.IsClipboardFormatAvailable(13):
                result["text"] = clip.GetClipboardData(13)
            if clip.IsClipboardFormatAvailable(15):
                result["paths"] = list(clip.GetClipboardData(15))
            fmt = 0
            while True:
                fmt = clip.EnumClipboardFormats(fmt)
                if not fmt:
                    break
                try:
                    name = clip.GetClipboardFormatName(fmt)
                except Exception:
                    name = str(fmt)
                result["formats"].append(name)
            self.last_sequence = clip.GetClipboardSequenceNumber()
        finally:
            clip.CloseClipboard()
        return result

    def prepare(self):
        """A unique marker prevents stale or optimized-away same-text copies."""
        import uuid
        clip.OpenClipboard()
        try:
            clip.EmptyClipboard()
            clip.SetClipboardText("__WECOM_EXPORT_PENDING_" + uuid.uuid4().hex + "__", 13)
        finally:
            clip.CloseClipboard()
        self.last_sequence = clip.GetClipboardSequenceNumber()
        return self.last_sequence

    def restore(self):
        if self.last_sequence is None or clip.GetClipboardSequenceNumber() != self.last_sequence or not self.saved:
            return False
        try:
            clip.OpenClipboard()
            try:
                # CF_HDROP needs a DROPFILES structure when setting raw data.
                values = [(f, v) for f, v in self.saved if f != 15]
                for f, v in self.saved:
                    if f == 15:
                        import struct
                        encoded = ("\0".join(v) + "\0\0").encode("utf-16le")
                        values.append((15, struct.pack("IiiII", 20, 0, 0, 0, 1) + encoded))
                clip.EmptyClipboard()
                for fmt, value in values:
                    clip.SetClipboardData(fmt, value)
            finally:
                clip.CloseClipboard()
            return True
        except Exception:
            return False


class RecordUI:
    def __init__(self, hwnd, ocr, cancelled, lease, activate=False):
        if not is_record(hwnd):
            raise RuntimeError("目标不是企业微信合并转发记录窗口")
        self.hwnd, self.ocr, self.cancelled, self.lease = hwnd, ocr, cancelled, lease
        self.root = Desktop(backend="win32").window(handle=hwnd).wrapper_object()
        if activate:
            self.root.restore()
            self.root.set_focus()
            time.sleep(.3)
        self.rect = tuple(win32gui.GetWindowRect(hwnd))
        self.dpi = ctypes.windll.user32.GetDpiForWindow(hwnd) / 96
        self.top = round(84 * self.dpi)
        self.left = round(24 * self.dpi)
        self.guard()

    @property
    def width(self):
        return self.rect[2] - self.rect[0]

    @property
    def height(self):
        return self.rect[3] - self.rect[1]

    def menu(self):
        pid = win32process.GetWindowThreadProcessId(self.hwnd)[1]
        matches = []
        def visit(hwnd, _):
            if (win32gui.IsWindowVisible(hwnd) and win32gui.GetClassName(hwnd) == "DuiMenuWnd"
                    and win32process.GetWindowThreadProcessId(hwnd)[1] == pid):
                owner = win32gui.GetWindow(hwnd, win32con.GW_OWNER)
                if owner in (self.hwnd, 0) or win32gui.GetAncestor(owner, 2) == self.hwnd:
                    matches.append(hwnd)
        win32gui.EnumWindows(visit, None)
        if len(matches) > 1:
            raise RuntimeError("检测到多个菜单，无法安全确定目标")
        return matches[0] if matches else None

    def guard(self, allow_menu=False):
        if self.cancelled.is_set():
            raise Cancelled("用户取消")
        if not is_record(self.hwnd) or win32gui.IsIconic(self.hwnd):
            raise RuntimeError("记录窗口已关闭或最小化")
        if tuple(win32gui.GetWindowRect(self.hwnd)) != self.rect:
            raise RuntimeError("记录窗口位置或尺寸发生变化，已停止以防点击错位")
        foreground = win32gui.GetForegroundWindow()
        if foreground != self.hwnd and (not allow_menu or foreground != self.menu()):
            raise RuntimeError("前台窗口改变，已停止以防操作其他窗口")

    def click(self, x, y, button="left"):
        self.guard(allow_menu=True)
        point = (self.rect[0] + round(x), self.rect[1] + round(y))
        owner = win32gui.WindowFromPoint(point)
        if win32gui.GetAncestor(owner, 2) not in (self.hwnd, self.menu()):
            raise RuntimeError("目标坐标被其他窗口遮挡")
        mouse.click(button=button, coords=point)

    def dismiss(self):
        self.click(self.width * .62, self.top - 6 * self.dpi)
        time.sleep(.07)

    def capture(self):
        self.guard(allow_menu=True)
        return self.root.capture_as_image().convert("RGB")

    def copy(self, x, y):
        errors = []
        for attempt in range(2):
            self.guard(allow_menu=True)
            self.dismiss()
            try:
                return self._copy_once(x if not attempt else self.left + 8 * self.dpi, y)
            except Cancelled:
                raise
            except Exception as exc:
                self.guard(allow_menu=True)
                errors.append(str(exc))
                self.dismiss()
                time.sleep(.15)
        raise RuntimeError("；重试后仍失败：".join(errors))

    def _copy_once(self, x, y):
        self.guard()
        self.click(x, y, "right")
        menu = None
        for attempt in range(16):
            menu = self.menu()
            if menu:
                break
            if attempt == 7:
                # This client sometimes selects the item on the first right click.
                self.guard()
                self.click(x, y, "right")
            time.sleep(.05)
        if not menu:
            self.dismiss()
            raise RuntimeError("消息未出现可识别的原生菜单")
        time.sleep(.12)
        menu_root = Desktop(backend="win32").window(handle=menu).wrapper_object()
        picture = menu_root.capture_as_image()
        lines = self.ocr.read(picture, scale=3)
        matches = [line for line in lines if compact(line["text"]) == "复制"]
        if len(matches) != 1:
            enhanced = ImageOps.autocontrast(ImageOps.grayscale(picture))
            lines = self.ocr.read(enhanced, scale=4)
            matches = [line for line in lines if compact(line["text"]) == "复制"]
        if len(matches) != 1:
            from wecom_bulk.paths import debug_dir
            debug = debug_dir()
            picture.save(debug / f"failed-menu-{time.time_ns()}.png")
            self.dismiss()
            raise RuntimeError("菜单中未唯一识别到“复制”，未点击其他操作")
        line = matches[0]
        rect = win32gui.GetWindowRect(menu)
        before = self.lease.prepare()
        self.click(rect[0] - self.rect[0] + (line["x"] + line["right"]) / 2,
                   rect[1] - self.rect[1] + (line["y"] + line["bottom"]) / 2)
        value = self.lease.read_changed(before)
        for _ in range(10):
            if not self.menu():
                break
            time.sleep(.04)
        self.guard()
        self.dismiss()
        return value

    def scroll(self, direction, repeats=6):
        self.dismiss()
        self.guard()
        point = (self.rect[0] + round(self.width * .72), self.rect[1] + round(self.height * .6))
        for _ in range(repeats):
            self.guard()
            mouse.scroll(coords=point, wheel_dist=direction * 3)
            time.sleep(.045)
        time.sleep(.2)

    def save_as(self, x, y, folder):
        """Invoke only the observed Save As item, then the owned native file dialog."""
        self.dismiss()
        self.click(x, y, "right")
        menu = None
        for attempt in range(16):
            menu = self.menu()
            if menu:
                break
            if attempt == 7:
                self.click(x, y, "right")
            time.sleep(.05)
        if not menu:
            raise RuntimeError("未出现另存为菜单")
        root = Desktop(backend="win32").window(handle=menu).wrapper_object()
        rows = self.ocr.read(root.capture_as_image(), scale=3)
        matches = [r for r in rows if compact(r["text"]).rstrip(".…") == "另存为"]
        if len(matches) != 1:
            self.dismiss()
            raise RuntimeError("未唯一识别到原生“另存为”")
        row = matches[0]
        rect = win32gui.GetWindowRect(menu)
        self.click(rect[0] - self.rect[0] + (row["x"] + row["right"]) / 2,
                   rect[1] - self.rect[1] + (row["y"] + row["bottom"]) / 2)
        pid = win32process.GetWindowThreadProcessId(self.hwnd)[1]
        dialog = None
        for _ in range(60):
            if self.cancelled.is_set():
                raise Cancelled("用户取消（如保存窗口仍在，请手动取消该窗口）")
            foreground = win32gui.GetForegroundWindow()
            if (win32gui.GetClassName(foreground) == "#32770" and
                    win32process.GetWindowThreadProcessId(foreground)[1] == pid):
                candidate = Desktop(backend="uia").window(handle=foreground).wrapper_object()
                edits = [n for n in candidate.descendants(control_type="Edit") if n.element_info.automation_id == "1001"]
                buttons = [n for n in candidate.descendants(control_type="Button") if n.element_info.automation_id == "1" and "保存" in n.window_text()]
                if len(edits) == len(buttons) == 1:
                    dialog = candidate
                    edit, save = edits[0], buttons[0]
                    break
            time.sleep(.1)
        if dialog is None:
            raise RuntimeError("原生保存窗口无法识别；未操作未知对话框")
        original_name = Path(edit.get_value()).name
        if not original_name:
            raise RuntimeError("原生保存窗口未提供文件名")
        import uuid
        destination = Path(folder) / (uuid.uuid4().hex[:8] + "_" + safe_name(original_name))
        edit.set_edit_text(str(destination))
        save.invoke()
        previous = None
        for _ in range(150):
            if self.cancelled.is_set():
                raise Cancelled("用户取消")
            if destination.is_file() and destination.stat().st_size > 0:
                current = destination.stat().st_size
                if current == previous:
                    self.guard()
                    return destination, original_name
                previous = current
            time.sleep(.1)
        raise RuntimeError("原生保存没有在限定时间内完成")

    def scroll_thumb(self, picture):
        x = self.width - round(8 * self.dpi)
        y0, y1 = round(89 * self.dpi), self.height - round(9 * self.dpi)
        run, runs = [], []
        for y in range(y0, y1):
            r, g, b = picture.getpixel((x, y))[:3]
            if 170 <= r <= 215 and abs(r - g) < 8 and abs(g - b) < 8:
                run.append(y)
            else:
                if len(run) >= round(10 * self.dpi):
                    runs.append((run[0], run[-1]))
                run = []
        if len(run) >= round(10 * self.dpi):
            runs.append((run[0], run[-1]))
        if len(runs) != 1:
            return None
        top, bottom = runs[0]
        return {"x": x, "top": top, "bottom": bottom,
                "at_top": top <= y0 + round(3 * self.dpi),
                "at_bottom": bottom >= y1 - round(3 * self.dpi)}

    def go_top(self):
        self.dismiss()
        # Wheel input also reveals the client's transient scrollbar.
        self.scroll(1, repeats=1)
        picture = self.capture()
        thumb = self.scroll_thumb(picture)
        if thumb and not thumb["at_top"]:
            self.guard()
            x = self.rect[0] + thumb["x"]
            y = self.rect[1] + (thumb["top"] + thumb["bottom"]) // 2
            mouse.press(coords=(x, y))
            try:
                mouse.move(coords=(x, self.rect[1] + round(89 * self.dpi)))
            finally:
                mouse.release(coords=(x, self.rect[1] + round(89 * self.dpi)))
            time.sleep(.35)
            self.dismiss()
            picture = self.capture()
        # Verify stationary content; use bounded wheel batches if the scrollbar is hidden.
        for _ in range(80):
            before = self.body_hash(picture)
            self.scroll(1, repeats=8)
            after = self.capture()
            info = self.scroll_thumb(after)
            if (info and info["at_top"]) or before == self.body_hash(after):
                return True
            picture = after
        return False

    def body_hash(self, image):
        return hashlib.sha256(image.crop((self.left, self.top, self.width - 20, self.height - 10)).tobytes()).hexdigest()


def header_rows(lines, width, top, bottom, image=None):
    # OCR can split sender and timestamp into separate runs on the same baseline.
    grouped = []
    for line in sorted(lines, key=lambda item: (item["y"], item["x"])):
        group = next((g for g in grouped if abs((g["y"] + g["bottom"]) / 2 - (line["y"] + line["bottom"]) / 2) < 7), None)
        if group is None:
            grouped.append({**line, "parts": [line]})
        else:
            group["parts"].append(line)
            group.update(x=min(group["x"], line["x"]), y=min(group["y"], line["y"]),
                         right=max(group["right"], line["right"]), bottom=max(group["bottom"], line["bottom"]))
    for group in grouped:
        group["text"] = " ".join(part["text"] for part in sorted(group.pop("parts"), key=lambda item: item["x"]))
    result = []
    for line in grouped:
        text = compact(line["text"])
        if line["x"] > width * .12 or line["y"] < top or line["bottom"] > bottom - 22:
            continue
        match = re.search(r"(?:20\d\d/)?\d{1,2}/\d{1,2}(?:上午|下午|凌晨|晚上|中午)?", text)
        if not match:
            match = re.search(r"(?:昨天|今天|星期[一二三四五六日天])(?:上午|下午)?", text)
        if match and match.start() > 0:
            if image is not None:
                crop = ImageOps.grayscale(image.crop((max(0, int(line["x"])), max(0, int(line["y"])),
                                                        min(width, int(line["right"]) + 1), int(line["bottom"]) + 1)))
                histogram = crop.histogram()
                ink = sum(histogram[:210])
                if not ink or sum(histogram[:90]) / ink > .20:
                    continue
            result.append({**line, "sender": text[:match.start()], "time": text[match.start():], "raw": line["text"]})
    return sorted(result, key=lambda line: line["y"])


def header_fingerprint(image, row, left, width):
    # Mask the pale watermark; retain sender/time pixels for overlap alignment.
    crop = image.crop((left, max(0, round(row["y"]) - 2), min(width - 25, round(row["right"]) + 3), round(row["bottom"]) + 3))
    ink = ImageOps.grayscale(crop).point(lambda value: 0 if value < 210 else 255)
    box = ImageOps.invert(ink).getbbox()
    if box:
        ink = ink.crop(box)
    return hashlib.sha256(ink.tobytes() + str(ink.size).encode()).hexdigest()
