"""Export only the user's opened ForwardMessageWnd, without client internals."""
from __future__ import annotations

from dataclasses import asdict
import hashlib
import json
import os
from pathlib import Path
import threading
import tempfile
import time

import win32gui
import win32api
from PIL import ImageOps
from pywinauto import mouse

from .archive import Archive, Asset, Message, overlap_merge
from .native import (Cancelled, ClipboardLease, RecordUI, compact, foreground_record,
                     header_fingerprint, header_rows, records)
from .probe import process_path
from .ocr import LocalOCR


IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".tif", ".tiff", ".heic"}


class Exporter:
    def __init__(self, output=None, progress=print, cancel=None,
                 max_pages=200, max_depth=5):
        from wecom_bulk.paths import default_home
        self.output = Path(output) if output is not None else (default_home() / "exports")
        self.progress = progress
        self.cancel = cancel or threading.Event()
        self.max_pages = max_pages
        self.max_depth = max_depth
        self.archive = None
        self.page_number = 0
        self.all_bounds = True
        self.lease = None

    def run(self, hwnd=None, activate=False, open_folder=True):
        hwnd = hwnd or foreground_record()
        self.output.mkdir(parents=True, exist_ok=True)
        self.archive = archive = Archive(self.output, "企业微信合并聊天记录")
        source = {"hwnd": hwnd, "window_class": "ForwardMessageWnd", "client_version": "5.0.13.6012",
                  "mode": "native_clipboard_with_local_ocr_layout",
                  "metadata": "姓名和时间来自本地 OCR，未经逐字校验，可能有错字或数字错误",
                  "no_database_access": True}
        try:
            version = win32api.GetFileVersionInfo(process_path(hwnd), "\\")
            major, minor = version["FileVersionMS"], version["FileVersionLS"]
            source["client_version"] = f"{major >> 16}.{major & 65535}.{minor >> 16}.{minor & 65535}"
        except Exception:
            source["client_version"] = "unknown"
        self.source = source
        archive.issue("OCR_METADATA", "本机无可用消息无障碍树；姓名、时间由本地 OCR 读取，须对照截图核对。")
        outcome = "partial"
        try:
            self.lease = ClipboardLease()
            with LocalOCR() as ocr:
                ui = RecordUI(hwnd, ocr, self.cancel, self.lease, activate=activate)
                self._record(ui, archive.messages, "", 0)
            if self.all_bounds:
                archive.coverage = "visual_top_and_bottom_reached_not_proof_of_message_completeness"
                outcome = "finished_needs_review"
        except Cancelled:
            archive.cancelled = True
            archive.issue("CANCELLED", "用户取消；已获取的内容保留。")
            outcome = "cancelled"
        except Exception as exc:
            archive.issue("STOPPED", str(exc))
            self.progress("已停止：" + str(exc))
        finally:
            if self.lease:
                source["clipboard_restored"] = self.lease.restore()
            report = archive.finish(source, outcome)
            self.progress(f"导出状态 {outcome}：{report['counts']['messages']} 条；目录 {archive.root}")
            if open_folder:
                os.startfile(archive.root)
        return archive.root, report

    def _record(self, ui, destination, prefix, depth):
        if depth > self.max_depth:
            self.archive.issue("NESTING_LIMIT", f"超过嵌套深度限制 {self.max_depth}", prefix)
            self.all_bounds = False
            return
        self.progress(f"定位记录开头（层级 {depth}）…")
        top_reached = ui.go_top()
        if not top_reached:
            self.archive.issue("TOP_UNVERIFIED", "未确认到达记录开头", prefix or None)
            self.all_bounds = False
        keys = []
        unchanged = 0
        bottom_reached = False
        for local_page in range(1, self.max_pages + 1):
            ui.guard()
            ui.dismiss()
            picture = ui.capture()
            self.page_number += 1
            name = f"p{self.page_number:04d}"
            screenshot = f"screenshots/{name}.png"
            picture.save(self.archive.root / screenshot)
            self.progress(f"第 {self.page_number} 页：识别消息位置…")
            lines = ui.ocr.read(picture, evidence=self.archive.root / f"evidence/{name}-ocr.json")
            rows = header_rows(lines, picture.width, ui.top, picture.height, image=picture)
            (self.archive.root / f"evidence/{name}-layout.json").write_text(
                json.dumps({"rows": rows, "scrollbar": ui.scroll_thumb(picture), "depth": depth}, ensure_ascii=False, indent=2), encoding="utf-8")
            candidates = []
            interrupted = False
            for i, row in enumerate(rows):
                if self.cancel.is_set():
                    interrupted = True
                    break
                ui.guard()
                region_end = rows[i + 1]["y"] - 12 * ui.dpi if i + 1 < len(rows) else picture.height - 8 * ui.dpi
                body_top = row["bottom"] + 5 * ui.dpi
                if region_end - body_top < 32 * ui.dpi:
                    continue
                x, y = self._body_point(picture, row, region_end, ui, lines)
                body_lines = [line["text"] for line in lines if body_top <= line["y"] < region_end and line["x"] < picture.width * .8]
                header_key = header_fingerprint(picture, row, ui.left, picture.width)
                self.progress(f"第 {self.page_number} 页：原生复制 {i + 1}/{len(rows)}…")
                try:
                    value = ui.copy(x, y)
                    error = None
                except Cancelled:
                    interrupted = True
                    break
                except Exception as exc:
                    # Never continue after a focus/geometry/cancellation failure.
                    ui.guard(allow_menu=True)
                    ui.dismiss()
                    error = str(exc)
                    value = {"text": "\n".join(body_lines), "paths": [], "formats": [], "fallback": True}
                content_key = hashlib.sha256((value["text"] + "\n" + "\n".join(value["paths"])).encode("utf-8")).hexdigest()
                # Native bytes/text and ordered overlap survive OCR and watermark variation.
                candidates.append({"key": content_key, "header_key": header_key,
                                   "row": row, "value": value, "error": error, "point": (x, y), "body_lines": body_lines})
            page_keys = [item["key"] for item in candidates]
            merged, overlap = overlap_merge(keys, page_keys)
            possible = [n for n in range(1, min(len(keys), len(page_keys)) + 1) if keys[-n:] == page_keys[:n]]
            if len(possible) > 1:
                self.archive.issue("AMBIGUOUS_OVERLAP", f"第 {self.page_number} 页重复内容造成多个可能接缝，须核对截图。", prefix or None)
                self.all_bounds = False
            if keys and candidates and not overlap:
                self.archive.issue("PAGE_JOIN_UNVERIFIED", f"第 {self.page_number} 页没有可确认的消息重叠；可能存在重复或漏项，须核对页面截图。", prefix or None)
                self.all_bounds = False
            if len(page_keys) != len(set(page_keys)):
                self.archive.issue("IDENTICAL_MESSAGES", f"第 {self.page_number} 页存在完全相同的消息和时间；保留页内重复，翻页接缝须核对。", prefix or None)
            for item in candidates[overlap:]:
                mid = f"{prefix}{len(destination) + 1:04d}"
                value, row = item["value"], item["row"]
                message = Message(mid, row["sender"], row["time"], value["text"],
                                  evidence=[screenshot, f"evidence/{name}-ocr.json"])
                message.warnings.append("姓名和时间由本地 OCR 读取，未经逐字校验")
                header_path = self.archive.root / f"evidence/{mid}-header.png"
                picture.crop((ui.left, max(ui.top, int(row["y"]) - 4), min(picture.width - 20, int(row["right"]) + 5), int(row["bottom"]) + 5)).save(header_path)
                message.evidence.append(header_path.relative_to(self.archive.root).as_posix())
                destination.append(message)
                if item["error"]:
                    message.kind = "ocr_fallback"
                    message.warnings.append("正文为 OCR 兜底，可能存在错字：" + item["error"])
                    self.archive.issue("COPY_FAILED", item["error"], mid)
                    self.all_bounds = False
                for path_text in value["paths"]:
                    path = Path(path_text)
                    kind = "attachment" if compact(value["text"]).startswith("[文件:") else ("image" if path.suffix.lower() in IMAGE_EXTENSIONS else "attachment")
                    asset = Asset(kind, path.name, provenance="native_copy_CF_HDROP")
                    message.assets.append(asset)
                    if path_text.startswith("\\\\"):
                        asset.reason = "未自动访问网络共享路径"
                    else:
                        self.archive.save_asset(path, asset, mid)
                    if asset.status != "success":
                        if len(value["paths"]) == 1 and not interrupted:
                            self._save_native(ui, item["point"], asset, mid)
                    if asset.status != "success":
                        self.archive.issue("ASSET_FAILED", asset.reason, mid)
                        self.all_bounds = False
                if message.assets:
                    message.kind = "image" if all(a.kind == "image" for a in message.assets) else "attachment"
                elif compact(value["text"]) in ("[图片]", "[文件]", "[视频]", "[语音]") or compact(value["text"]).startswith("[文件:") or "8" in value["formats"] or "17" in value["formats"]:
                    kind = "image" if "图片" in value["text"] else "attachment"
                    if "8" in value["formats"] or "17" in value["formats"]:
                        kind = "image"
                    asset = Asset(kind, value["text"] or "未取得路径的图片", reason="原生复制未提供可读原文件路径；未用截图冒充原文件")
                    message.assets.append(asset)
                    message.kind = kind
                    if not interrupted:
                        self._save_native(ui, item["point"], asset, mid)
                    if asset.status != "success":
                        self.archive.issue("ASSET_UNAVAILABLE", asset.reason, mid)
                        self.all_bounds = False
                elif compact(value["text"]) in ("[聊天记录]", "[合并转发]", "[聊天记录消息]"):
                    message.kind = "nested"
                    if not interrupted:
                        self._nested(ui, message, item["point"], depth)
                elif not value["text"].strip():
                    message.kind = "unsupported"
                    message.warnings.append("原生复制未提供正文或文件；内容保留在页面截图中")
                    self.archive.issue("CONTENT_UNAVAILABLE", "消息未提供可获取正文或文件", mid)
                    self.all_bounds = False
                evidence = {"message_id": mid, "native_formats": value["formats"], "native_text": value["text"],
                            "native_file_names": [Path(path).name for path in value["paths"]], "header_raw_ocr": row["raw"]}
                (self.archive.root / f"evidence/{mid}-copy.json").write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")
            keys = merged
            self.archive.finish(self.source, "running")
            if interrupted:
                raise Cancelled("用户取消")
            ui.dismiss()
            before = ui.capture()
            thumb = ui.scroll_thumb(before)
            if thumb and thumb["at_bottom"]:
                bottom_reached = True
                break
            before_hash = ui.body_hash(before)
            ui.scroll(-1)
            after = ui.capture()
            after_hash = ui.body_hash(after)
            unchanged = unchanged + 1 if before_hash == after_hash else 0
            if unchanged >= 2:
                bottom_reached = True
                break
            if not rows:
                self.archive.issue("NO_HEADERS_ON_PAGE", f"第 {self.page_number} 页未读到消息头（可能为长消息或识别失败）；已保留截图。", prefix or None)
                self.all_bounds = False
        if not bottom_reached:
            self.archive.issue("PAGE_LIMIT", f"达到 {self.max_pages} 页上限，未证明到达末尾。", prefix or None)
            self.all_bounds = False
        self.progress(f"层级 {depth} 已获取 {len(destination)} 条消息；底部确认：{bottom_reached}")

    def _save_native(self, ui, point, asset, mid):
        self.progress(f"{mid}：尝试原生另存为…")
        try:
            with tempfile.TemporaryDirectory(prefix="native-save-") as folder:
                path, label = ui.save_as(*point, Path(folder))
                asset.label, asset.provenance = label, "native_save_as"
                self.archive.save_asset(path, asset, mid)
        except Cancelled:
            raise
        except Exception as exc:
            asset.reason += "；另存为失败：" + str(exc)
            ui.guard(allow_menu=True)
            ui.dismiss()

    def _body_point(self, picture, row, end, ui, lines):
        top = round(row["bottom"] + 6 * ui.dpi)
        body_lines = [line for line in lines if top <= line["y"] < min(end, top + 55 * ui.dpi)
                      and line["x"] < picture.width * .4]
        if body_lines:
            line = min(body_lines, key=lambda line: line["y"])
            return (line["x"] + line["right"]) / 2, (line["y"] + line["bottom"]) / 2
        return ui.left + round(8 * ui.dpi), min(round(end) - 4, top + round(10 * ui.dpi))

    def _nested(self, ui, message, point, depth):
        if depth >= self.max_depth:
            self.archive.issue("NESTING_LIMIT", "达到最大嵌套深度", message.id)
            self.all_bounds = False
            return
        known = {w["hwnd"] for w in records()}
        ui.dismiss()
        ui.guard()
        x, y = point
        mouse.double_click(coords=(ui.rect[0] + round(x), ui.rect[1] + round(y)), interval=.12)
        new = []
        for _ in range(30):
            new = [w for w in records() if w["hwnd"] not in known]
            if new:
                break
            time.sleep(.1)
        if len(new) != 1:
            self.archive.issue("NESTED_UNAVAILABLE", "未出现唯一新嵌套记录窗口；没有自动猜测返回路径。", message.id)
            self.all_bounds = False
            ui.guard()
            return
        child = RecordUI(new[0]["hwnd"], ui.ocr, self.cancel, self.lease)
        try:
            self._record(child, message.children, message.id + ".", depth + 1)
        finally:
            # Close only the exact new record window opened by this operation.
            if win32gui.IsWindow(child.hwnd):
                win32gui.PostMessage(child.hwnd, 0x0010, 0, 0)
                time.sleep(.15)
            if win32gui.GetForegroundWindow() == ui.hwnd:
                ui.guard()
