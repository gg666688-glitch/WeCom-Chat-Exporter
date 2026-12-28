"""Conservative one-card acquisition. No message sending or process modification."""
from __future__ import annotations
from collections import Counter
import hashlib
from pathlib import Path
import struct
import threading
import time
import uuid

from PIL import Image, ImageChops, ImageDraw, ImageOps
import win32api
import win32clipboard as clipboard
import win32con
import win32gui
import win32process
from pywinauto import Desktop, mouse

from wecom_export.probe import process_path
from .export import parse, one
from .paths import debug_dir
from .wire import clipboard_messages, fields


class AcquisitionError(RuntimeError):
    pass


def open_clipboard_retry(retries: int = 15, delay: float = 0.03):
    """Open the Windows clipboard with brief retry for transient lock contention."""
    last_error = None
    for attempt in range(retries):
        try:
            clipboard.OpenClipboard()
            return
        except Exception as exc:
            last_error = exc
            if attempt + 1 < retries:
                time.sleep(delay)
    raise AcquisitionError("系统剪贴板暂时被其他程序占用，请稍后重试。") from last_error


def _activate_window(hwnd: int, timeout: float = 0.6) -> bool:
    """Bring an already-visible WeCom window under the cursor to the foreground."""
    if win32gui.GetForegroundWindow() == hwnd:
        return True
    try:
        if win32gui.IsIconic(hwnd):
            win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
        win32gui.SetForegroundWindow(hwnd)
    except Exception:
        try:
            Desktop(backend="win32").window(handle=hwnd).wrapper_object().set_focus()
        except Exception:
            pass
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if win32gui.GetForegroundWindow() == hwnd:
            return True
        time.sleep(0.025)
    return win32gui.GetForegroundWindow() == hwnd


def compact(value):
    return "".join(value.split())


class Freshness:
    """Metadata only: startup clipboard is untrusted; successful sources consumed once."""
    def __init__(self, initial_sequence, clock=time.monotonic):
        self.sequence = initial_sequence
        self.clock = clock
        self.changed_at = None
        self.consumed = set()

    def observe(self, sequence):
        if sequence != self.sequence:
            self.sequence = sequence
            self.changed_at = self.clock()

    def require(self, sequence, max_age=120):
        self.observe(sequence)
        if self.changed_at is None or self.clock() - self.changed_at > max_age:
            raise AcquisitionError("请在启动本工具后重新复制整张卡片，再用手动入口导出（有效期 2 分钟）。")
        if sequence in self.consumed:
            raise AcquisitionError("这份剪贴板记录已经使用过；请重新复制，防止重复导出旧记录。")

    def consume(self, sequence):
        self.consumed.add(sequence)


def read_card(expected_sequence=None):
    native = clipboard.RegisterClipboardFormat("WeWork Message")
    open_clipboard_retry()
    try:
        sequence = clipboard.GetClipboardSequenceNumber()
        if expected_sequence is not None and sequence != expected_sequence:
            raise AcquisitionError("剪贴板在检查期间改变，已停止，未读取旧记录。")
        owner = clipboard.GetClipboardOwner()
        if not owner or Path(process_path(owner)).name.lower() != "wxwork.exe":
            raise AcquisitionError("剪贴板来源不是企业微信。")
        if not clipboard.IsClipboardFormatAvailable(native):
            raise AcquisitionError("剪贴板没有企业微信整卡对象。")
        data = clipboard.GetClipboardData(native)
        if not isinstance(data, bytes) or len(data) > 64 * 1024 * 1024:
            raise AcquisitionError("剪贴板对象大小或格式不在支持范围。")
    finally:
        clipboard.CloseClipboard()
    try:
        decoded = parse(data)
    except (ValueError, UnicodeError, TypeError, KeyError) as exc:
        try:
            roots=clipboard_messages(data)
            if len(roots)==1 and one(fields(roots[0]),7) in (1,2):
                raise AcquisitionError('企业微信返回了单条图片或文字对象，当前批量入口不能读取；请把相邻消息一起纳入范围后重试。') from exc
        except (ValueError,UnicodeError,TypeError):pass
        raise AcquisitionError("复制的不是受支持的合并聊天记录整卡；未导出。") from exc
    return data, decoded, sequence


class ClipboardBackup:
    def __init__(self):
        self.saved = []
        self.last_sequence = None
        open_clipboard_retry()
        try:
            fmt = 0
            while True:
                fmt = clipboard.EnumClipboardFormats(fmt)
                if not fmt:
                    break
                try:
                    name = clipboard.GetClipboardFormatName(fmt)
                except Exception:
                    name = ""
                if fmt not in (13, 15, 8, 17) and name not in ("HTML Format", "Rich Text Format", "WeWork Message", "WeChat_RichEdit_Format"):
                    continue
                try:
                    value = clipboard.GetClipboardData(fmt)
                except Exception:
                    continue
                if isinstance(value, (str, bytes, tuple)):
                    self.saved.append((fmt, value))
        finally:
            clipboard.CloseClipboard()

    def mark(self):
        open_clipboard_retry()
        try:
            clipboard.EmptyClipboard()
            clipboard.SetClipboardText("__WE_COM_CARD_PENDING_" + uuid.uuid4().hex, 13)
        finally:
            clipboard.CloseClipboard()
        self.last_sequence = clipboard.GetClipboardSequenceNumber()
        return self.last_sequence

    def restore(self):
        if self.last_sequence is None or clipboard.GetClipboardSequenceNumber() != self.last_sequence:
            return False
        open_clipboard_retry()
        try:
            if clipboard.GetClipboardSequenceNumber() != self.last_sequence:
                return False
            clipboard.EmptyClipboard()
            for fmt, value in self.saved:
                if fmt == 15:
                    value = struct.pack("IiiII", 20, 0, 0, 0, 1) + ("\0".join(value) + "\0\0").encode("utf-16le")
                try:
                    clipboard.SetClipboardData(fmt, value)
                except Exception:
                    pass
        finally:
            clipboard.CloseClipboard()
        return True


def bubble_box(image, point, scale=1.25):
    """Locate a connected native bubble background; no dependence on private client data."""
    x, y = map(round, point)
    if not (image.width * .26 < x < image.width - 10 and 75 * scale < y < image.height - 100 * scale):
        raise AcquisitionError("鼠标不在会话消息区域。")
    rgb = image.convert("RGB")
    patch = rgb.crop((max(0, x - 12), max(0, y - 12), x + 13, y + 13))
    colors = Counter(patch.getdata())
    choices = [(color, count) for color, count in colors.items() if min(color) > 160]
    if not choices:
        raise AcquisitionError("鼠标位置不是受支持的聊天记录卡片。")
    color = max(choices, key=lambda pair: pair[1])[0]
    difference = ImageChops.difference(rgb, Image.new("RGB", rgb.size, color))
    channels = difference.split()
    maximum = ImageChops.lighter(ImageChops.lighter(channels[0], channels[1]), channels[2])
    mask = maximum.point(lambda value: 1 if value <= 1 else 0)
    seeds = [(px, py) for py in range(max(0, y - 8), min(rgb.height, y + 9))
             for px in range(max(0, x - 8), min(rgb.width, x + 9)) if mask.getpixel((px, py)) == 1]
    if not seeds:
        raise AcquisitionError("无法确认卡片边界。")
    seed = min(seeds, key=lambda p: (p[0] - x) ** 2 + (p[1] - y) ** 2)
    ImageDraw.floodfill(mask, seed, 2)
    box = mask.point(lambda value: 255 if value == 2 else 0).getbbox()
    if box is None:
        raise AcquisitionError("无法确认卡片区域。")
    left, top, right, bottom = box
    width, height = right - left, bottom - top
    if not (180 * scale <= width <= 440 * scale and 60 * scale <= height <= 230 * scale
            and left <= x < right and top <= y < bottom and left > rgb.width * .26):
        raise AcquisitionError("鼠标所指不是合并记录卡片的受支持布局。")
    return box


def recognize_card(image, point, ocr, scale=1.25):
    box = bubble_box(image, point, scale)
    crop = image.crop(box)
    rows = ocr.read(crop, scale=3)
    titles = [row for row in rows if "聊天记录" in compact(row["text"]) and row["y"] < 45 * scale]
    if not titles:
        raise AcquisitionError("卡片标题未明确识别为聊天记录；未复制任何消息。可改用手动复制入口。")
    cutoff = max(row["bottom"] for row in titles)
    previews = 0
    for row in rows:
        if row["y"] <= cutoff + 3:
            continue
        piece = ImageOps.grayscale(crop.crop((int(row["x"]), int(row["y"]), int(row["right"]) + 1, int(row["bottom"]) + 1)))
        histogram = piece.histogram()
        medium = sum(histogram[90:210])
        if medium > 20 and sum(histogram[:80]) < medium * .35:
            previews += 1
    if previews < 2:
        raise AcquisitionError("未确认聊天记录卡片的摘要布局；未复制任何消息。")
    return {"box": box, "preview_lines": previews}


def target_now():
    point = win32api.GetCursorPos()
    under = win32gui.WindowFromPoint(point)
    hover_hwnd = win32gui.GetAncestor(under, 2) if under else 0
    foreground = win32gui.GetForegroundWindow()

    def _window_meta(hwnd):
        if not hwnd:
            return "", ""
        try:
            cls = win32gui.GetClassName(hwnd)
        except Exception:
            cls = ""
        exe = Path(process_path(hwnd)).name.lower() if hwnd else ""
        return cls, exe

    hover_cls, hover_exe = _window_meta(hover_hwnd)
    fg_cls, fg_exe = _window_meta(foreground)

    if (hover_cls == "ForwardMessageWnd" and hover_exe in ("wxwork.exe", "")) or (
        fg_cls == "ForwardMessageWnd" and fg_exe == "wxwork.exe" and hover_hwnd == foreground
    ):
        raise AcquisitionError("详情窗口暂不支持直接导出。请返回原会话，悬停整张合并记录卡片后按 Ctrl+Alt+E；无需手动复制。")

    if hover_cls == "WeWorkWindow":
        if not hover_exe:
            raise AcquisitionError("无法访问企业微信进程（企业微信可能以管理员权限运行）。请以相同权限运行本工具，或改用手动复制入口。")
        if hover_exe == "wxwork.exe":
            return {
                "hwnd": hover_hwnd,
                "point": point,
                "rect": win32gui.GetWindowRect(hover_hwnd),
                "needs_activate": foreground != hover_hwnd,
            }

    raise AcquisitionError("请将鼠标停在企业微信原会话的合并记录卡片上，再按 Ctrl+Alt+E。")


def validate_hover_card(data):
    """Distinguish one native forwarded record from native multi-selection/text."""
    roots = clipboard_messages(data)
    if len(roots) != 1:
        raise AcquisitionError('悬停入口只接受一张合并记录卡片。未导出。')
    root = fields(roots[0])
    own = one(root, 5)
    native_identity = (one(root,3)==1 and isinstance(one(root,1),int) and one(root,1)>0
                       and isinstance(one(root,2),int) and one(root,2)>0
                       and isinstance(one(root,12),int) and 946684800<one(root,12)<4102444800)
    if one(root, 7) != 4 or not ((isinstance(own,int) and own>0) or (own==0 and native_identity)):
        raise AcquisitionError('原生复制对象不是合并记录卡片，已拒绝导出并尝试恢复剪贴板。')


def _find_copy_row(picture, ocr, scale):
    """Locate the unique native '复制' menu item with contrast fallback."""
    text_left = min(round(28 * scale), max(0, picture.width // 3))
    text_right = max(text_left + 16, picture.width - 6)
    text_picture = picture.crop((text_left, 0, text_right, picture.height))
    rows = ocr.read(text_picture, scale=4)
    for row in rows:
        row["x"] += text_left
        row["right"] += text_left
    copies = [row for row in rows if compact(row["text"]) == "复制"]
    if len(copies) == 1:
        return copies[0], rows
    enhanced = ImageOps.autocontrast(ImageOps.grayscale(text_picture)).convert("RGB")
    rows_retry = ocr.read(enhanced, scale=4)
    for row in rows_retry:
        row["x"] += text_left
        row["right"] += text_left
    copies = [row for row in rows_retry if compact(row["text"]) == "复制"]
    if len(copies) == 1:
        return copies[0], rows_retry
    return None, rows


def hover_copy(target, ocr, cancel=None, home: Path | None = None):
    started = time.perf_counter()
    cancel = cancel or threading.Event()
    hwnd, point, rect = target["hwnd"], target["point"], tuple(target["rect"])
    import ctypes
    scale = ctypes.windll.user32.GetDpiForWindow(hwnd) / 96 if win32gui.IsWindow(hwnd) else 1.0
    jitter_limit = max(16, round(18 * scale))

    for _ in range(200):
        if cancel.is_set():
            raise AcquisitionError("已取消读取。")
        if not any(win32api.GetAsyncKeyState(key) & 0x8000 for key in (win32con.VK_CONTROL, win32con.VK_MENU, win32con.VK_SHIFT)):
            break
        time.sleep(.01)
    else:
        raise AcquisitionError("请松开快捷键后重试。")

    if target.get("needs_activate") or win32gui.GetForegroundWindow() != hwnd:
        if not win32gui.IsWindow(hwnd) or win32gui.IsIconic(hwnd):
            raise AcquisitionError("企业微信窗口已关闭或最小化，请恢复后重试。")
        under = win32gui.WindowFromPoint(point)
        if not under or win32gui.GetAncestor(under, 2) != hwnd:
            raise AcquisitionError("目标卡片已被其他窗口遮挡，请先显示企业微信窗口。")
        if not _activate_window(hwnd):
            raise AcquisitionError("无法切换到企业微信前台窗口，请先点击一下企业微信窗口再按 Ctrl+Alt+E。")
        rect = tuple(win32gui.GetWindowRect(hwnd))

    def guard(check_mouse=False):
        if cancel.is_set():
            raise AcquisitionError("已取消读取。")
        if (not win32gui.IsWindow(hwnd) or win32gui.IsIconic(hwnd) or win32gui.GetForegroundWindow() != hwnd
                or tuple(win32gui.GetWindowRect(hwnd)) != rect):
            raise AcquisitionError("前台窗口或位置改变，已停止读取。")
        if check_mouse:
            current = win32api.GetCursorPos()
            if max(abs(a - b) for a, b in zip(current, point)) > jitter_limit:
                raise AcquisitionError("鼠标已移动，请重新悬停卡片后触发。")

    guard(True)
    width, height = rect[2] - rect[0], rect[3] - rect[1]
    x, y = point[0] - rect[0], point[1] - rect[1]
    left_bound = min(width * .24, 280 * scale) if width > 720 * scale else 16 * scale
    if not (left_bound < x < width - 10 and 48 * scale < y < height - 80 * scale):
        raise AcquisitionError("请悬停在原会话的消息卡片内部，避开标题、会话列表和输入工具栏。")
    recognized = {"validation": "fresh_native_forward_record_object", "title_ocr_required": False}
    guard(True)
    backup = ClipboardBackup()
    menu = None
    result = None
    try:
        before = backup.mark()
        pid = win32process.GetWindowThreadProcessId(hwnd)[1]
        for attempt in range(2):
            guard(True)
            mouse.click(button="right", coords=point)
            for _ in range(20):
                menus = []
                def visit(candidate, _):
                    if (win32gui.IsWindowVisible(candidate) and win32gui.GetClassName(candidate) == "DuiMenuWnd"
                            and win32process.GetWindowThreadProcessId(candidate)[1] == pid):
                        owner = win32gui.GetWindow(candidate, win32con.GW_OWNER)
                        if owner in (hwnd, 0) or win32gui.GetAncestor(owner, 2) == hwnd:
                            menus.append(candidate)
                win32gui.EnumWindows(visit, None)
                if len(menus) == 1:
                    menu = menus[0]
                    break
                time.sleep(.03)
            if menu:
                break
        if not menu:
            raise AcquisitionError("未出现可确认的企业微信原生菜单；请确认鼠标停在消息卡片内部后重试。")
        menu_root = Desktop(backend="win32").window(handle=menu).wrapper_object()
        previous_picture = None
        for _ in range(16):
            picture = menu_root.capture_as_image()
            if previous_picture is not None and picture.size == previous_picture.size and picture.tobytes() == previous_picture.tobytes():
                break
            previous_picture = picture
            time.sleep(.05)
        else:
            raise AcquisitionError("原生菜单仍在变化，未执行复制；请重试。")
        row, rows = _find_copy_row(picture, ocr, scale)
        if row is None:
            try:
                debug = debug_dir(home)
                menu_root.capture_as_image().save(debug / "last-menu.png")
                import json
                (debug / "last-menu-ocr.json").write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
            except OSError:
                pass
            raise AcquisitionError("原生菜单中没有唯一的“复制”，未执行其他菜单操作。")
        menu_rect = win32gui.GetWindowRect(menu)
        click_point = (menu_rect[0] + round((row["x"] + row["right"]) / 2), menu_rect[1] + round((row["y"] + row["bottom"]) / 2))
        if not win32gui.IsWindowVisible(menu) or win32gui.GetAncestor(win32gui.WindowFromPoint(click_point), 2) != menu:
            raise AcquisitionError("复制菜单已经变化，未向原窗口点击。")
        if clipboard.GetClipboardSequenceNumber() != before:
            raise AcquisitionError("复制前剪贴板被其他操作改变，已停止。")
        mouse.click(coords=click_point)
        deadline = time.monotonic() + 2.5
        while clipboard.GetClipboardSequenceNumber() == before and time.monotonic() < deadline:
            if cancel.is_set():
                raise AcquisitionError("已取消读取。")
            time.sleep(.025)
        after = clipboard.GetClipboardSequenceNumber()
        if after == before:
            raise AcquisitionError("企业微信未写入新剪贴板；未采用上一条记录。")
        backup.last_sequence = after
        data, decoded, sequence = read_card(after)
        validate_hover_card(data)
        result = {"source": "hover_native_copy", "clipboard_sequence": sequence,
                  "foreground_seconds": round(time.perf_counter() - started, 3), "acquisition_ocr_used": True, **recognized}
        return data, decoded, result
    finally:
        if menu and win32gui.IsWindow(menu) and win32gui.IsWindowVisible(menu):
            win32gui.PostMessage(menu, win32con.WM_CLOSE, 0, 0)
        try:
            restored = backup.restore()
        except Exception:
            restored = False
        if result is not None:
            result["clipboard_restored"] = restored
        if win32gui.GetForegroundWindow() == hwnd:
            try:
                win32api.SetCursorPos(point)
            except Exception:
                pass
