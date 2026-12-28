"""Lightweight Windows hotkey UI; bulk work runs outside the UI thread."""
from __future__ import annotations
import ctypes
from ctypes import wintypes
import hashlib
import os
from pathlib import Path
import queue
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox

import win32clipboard as clipboard

from wecom_export.ocr import LocalOCR
from . import APP_BUILD, APP_NAME, APP_VERSION, ordinary, ui
from .acquire import AcquisitionError, Freshness, hover_copy, read_card, target_now
from .control import Cancelled
from .native_dialogs import ask_directory
from .paths import ocr_temp_root
from .service import Service


class Hotkeys:
    def __init__(self, events, debounce_seconds: float = 0.25):
        self.events = events
        self.debounce_seconds = debounce_seconds
        self.thread_id = None
        self._last_fire: dict[int, float] = {}
        self.thread = threading.Thread(target=self.loop, daemon=True)
        self.thread.start()

    def _should_fire(self, ident: int) -> bool:
        if ident == 3:  # Cancel hotkey should never be debounced.
            return True
        now = time.monotonic()
        if now - self._last_fire.get(ident, 0.0) < self.debounce_seconds:
            return False
        self._last_fire[ident] = now
        return True

    def loop(self):
        if os.environ.get("WECOM_DISABLE_HOTKEYS") == "1":
            self.events.put(("isolated", "隔离模式：快捷键未启用"))
            return
        import win32api
        import win32gui

        self.thread_id = win32api.GetCurrentThreadId()
        user, registered = ctypes.windll.user32, []
        try:
            for ident, modifier, key, label in (
                (1, 0x4003, 69, "Ctrl+Alt+E"),
                (2, 0x4007, 69, "Ctrl+Alt+Shift+E"),
                (3, 0x4003, 0x79, "Ctrl+Alt+F10"),
                (4, 0x4003, 0x77, "Ctrl+Alt+F8"),
                (5, 0x4003, 0x78, "Ctrl+Alt+F9"),
            ):
                if not user.RegisterHotKey(None, ident, modifier, key):
                    self.events.put(("error", f"{label} 被占用。请关闭旧版工具或占用程序后重新启动。"))
                    return
                registered.append(ident)
            self.events.put(("ready", None))
            while True:
                result, msg = win32gui.GetMessage(None, 0, 0)
                if not result:
                    break
                if msg[1] != 0x0312:
                    continue
                ident = msg[2]
                if not self._should_fire(ident):
                    continue
                if ident == 1:
                    try:
                        self.events.put(("hover", target_now()))
                    except Exception as exc:
                        self.events.put(("status", str(exc)))
                elif ident == 2:
                    self.events.put(("manual", clipboard.GetClipboardSequenceNumber()))
                elif ident == 3:
                    self.events.put(("cancel", None))
                elif ident == 4:
                    try:
                        self.events.put(("range_begin", target_now()))
                    except Exception as exc:
                        self.events.put(("status", str(exc)))
                elif ident == 5:
                    try:
                        self.events.put(("range_finish", target_now()))
                    except Exception as exc:
                        self.events.put(("status", str(exc)))
        finally:
            for ident in registered:
                user.UnregisterHotKey(None, ident)

    def close(self):
        if self.thread_id:
            ctypes.windll.user32.PostThreadMessageW(self.thread_id, 0x12, 0, 0)


class Application:
    def __init__(self, root, service=None, auto_open=True):
        self.root, self.service, self.auto_open = root, service or Service(), auto_open
        self.events = queue.Queue()
        self.cancel = threading.Event()
        self.busy = self.closing = False
        self.active_kind = None
        self.hotkeys_ready = False
        self.fresh = Freshness(clipboard.GetClipboardSequenceNumber())
        self.job = self.service.last_job()
        self.range_state = None
        self._ocr = None
        self._ocr_lock = threading.Lock()
        ui.build(self)
        root.protocol("WM_DELETE_WINDOW", self.close)
        self.hotkeys = Hotkeys(self.events)
        self.note(f"已启动 v{APP_VERSION} ({APP_BUILD}) · 数据目录 {self.service.home}")
        self.update_summary()
        root.after(60, self.poll)

    def _get_ocr(self) -> LocalOCR:
        """Lazily initialize and reuse a persistent LocalOCR worker to eliminate cold-start lag."""
        with self._ocr_lock:
            if self._ocr is None or not self._ocr.is_alive():
                if self._ocr is not None:
                    try:
                        self._ocr.close()
                    except Exception:
                        pass
                self._ocr = LocalOCR(temp_root=ocr_temp_root(self.service.home))
            return self._ocr

    def _close_ocr(self):
        with self._ocr_lock:
            if self._ocr is not None:
                try:
                    self._ocr.close()
                except Exception:
                    pass
                self._ocr = None

    def _set_indicator(self, text: str, fg: str, bg: str):
        self.indicator.configure(text=text, fg=fg, bg=bg)
        if hasattr(self, "indicator_box"):
            self.indicator_box.configure(bg=bg)

    def note(self, text):
        from datetime import datetime

        path = self.service.state / "operation.log"
        try:
            with path.open("a", encoding="utf8") as stream:
                stream.write(datetime.now().astimezone().isoformat() + " " + text + "\n")
        except OSError:
            pass
        self.status.set(text)
        self.headline.configure(fg=ui.INK)
        self.log.configure(state="normal")
        self.log.insert("end", text + "\n")
        if int(self.log.index("end-1c").split(".")[0]) > 120:
            self.log.delete("1.0", "25.0")
        self.log.see("end")
        self.log.configure(state="disabled")

    def notify_in_background(self, text: str, level: str = "info", title: str = APP_NAME):
        """Show modern Toast-style hotkey feedback without stealing focus from WeCom."""
        import win32con
        import win32gui

        accent = {"info": ui.BLUE, "ok": ui.SUCCESS, "warn": ui.WARN, "error": ui.ERROR}.get(level, ui.BLUE)
        if hasattr(self, "_notice") and self._notice.winfo_exists():
            self._notice.destroy()
        notice = tk.Toplevel(self.root)
        self._notice = notice
        notice.overrideredirect(True)
        notice.configure(bg=ui.LINE)

        card = tk.Frame(notice, bg=ui.PAPER)
        card.pack(padx=1, pady=1, fill="both", expand=True)
        tk.Frame(card, bg=accent, width=4).pack(side="left", fill="y")
        body = tk.Frame(card, bg=ui.PAPER)
        body.pack(side="left", fill="both", expand=True, padx=(12, 16), pady=10)
        tk.Label(body, text=title, bg=ui.PAPER, fg=accent, font=(ui.FONT, 10, "bold"), anchor="w").pack(anchor="w")
        tk.Label(
            body,
            text=text,
            bg=ui.PAPER,
            fg=ui.INK,
            font=(ui.FONT, 10),
            wraplength=360,
            justify="left",
            anchor="w",
        ).pack(anchor="w", pady=(3, 0))

        notice.update_idletasks()
        width, height = notice.winfo_reqwidth(), notice.winfo_reqheight()
        notice.geometry(f"+{notice.winfo_screenwidth() - width - 24}+{notice.winfo_screenheight() - height - 72}")
        notice.attributes("-topmost", True)
        hwnd = notice.winfo_id()
        win32gui.SetWindowPos(
            hwnd,
            win32con.HWND_TOPMOST,
            0,
            0,
            0,
            0,
            win32con.SWP_NOMOVE | win32con.SWP_NOSIZE | win32con.SWP_NOACTIVATE,
        )
        notice.after(5500, lambda: notice.destroy() if notice.winfo_exists() else None)

    def _sync_ordinary_badge(self):
        if not hasattr(self, "ord_badge_box"):
            return
        acct = self.service.settings.get("ordinary_account", "")
        if acct and (Path(acct) / "CacheMapping").is_dir():
            self.ord_badge_box.configure(bg=ui.SUCCESS_BG)
            self.ord_badge_lbl.configure(text="✓ 已绑定账号", fg=ui.SUCCESS, bg=ui.SUCCESS_BG)
        else:
            self.ord_badge_box.configure(bg=ui.WARN_BG)
            self.ord_badge_lbl.configure(text="未设账号", fg=ui.WARN, bg=ui.WARN_BG)

    def _sync_result_badges(self, result):
        if not hasattr(self, "badges_row"):
            return
        for child in self.badges_row.winfo_children():
            child.destroy()
        px = getattr(self, "px", lambda n: n)
        if not result:
            self.badges_row.pack_forget()
            return
        outcomes = result.get("resource_outcomes", {})
        msgs = result["counts"]["messages"]
        orig = outcomes.get("original_md5_and_size_verified", 0)
        prev = outcomes.get("cached_preview_only", 0)
        miss = len(result.get("missing", []))
        unavail = result["counts"].get("messages_unavailable", 0)
        items = [
            (f"{msgs} 条消息", ui.INK, ui.CANVAS),
            (f"{orig} 个原文件", ui.SUB_INK, ui.CANVAS),
        ]
        if prev:
            items.append((f"{prev} 张缓存预览", ui.SUB_INK, ui.CANVAS))
        if miss:
            items.append((f"⚠ {miss} 项待补全", ui.WARN, ui.WARN_BG))
        elif unavail:
            items.append((f"⚠ {unavail} 条待核对", ui.WARN, ui.WARN_BG))
        else:
            items.append(("✓ 资源完整", ui.SUCCESS, ui.SUCCESS_BG))
        for text, fg, bg in items:
            box, _ = ui.pill_badge(self.badges_row, text, fg=fg, bg=bg, px=px, bold=text.startswith(("⚠", "✓")))
            box.pack(side="left", padx=(0, px(6)))
        self.badges_row.pack(fill="x", pady=(px(8), 0), before=self.details)

    def update_summary(self):
        self._sync_ordinary_badge()
        result = self.job.get("result") if self.job else None
        if result:
            outcomes = result["resource_outcomes"]
            self.summary.set(
                f"{result['counts']['messages']} 条消息  ·  {outcomes.get('original_md5_and_size_verified', 0)} 个原文件"
                f"  ·  {outcomes.get('cached_preview_only', 0)} 张预览图  ·  {len(result.get('missing', []))} 项待补全"
                f"  ·  {result['counts'].get('messages_unavailable', 0)} 条待核对"
            )
        else:
            self.summary.set("等待采集：在企微原会话悬停合并记录按 Ctrl+Alt+E，完成后自动打开保存窗口。")

        if self.busy:
            if self.hotkeys_ready:
                self._set_indicator("● 处理中", ui.BLUE, ui.INFO_BG)
            self.open_button.pack_forget()
            if hasattr(self, "project_folder_button"):
                self.project_folder_button.pack_forget()
            self.cancel_button.pack(side="right")
            self.details.pack_forget()
            if hasattr(self, "badges_row"):
                self.badges_row.pack_forget()
            self.track.pack(fill="x", pady=(10, 4), before=self.actions)
        else:
            if self.hotkeys_ready:
                self._set_indicator("● 已就绪", ui.SUCCESS, ui.SUCCESS_BG)
            self.cancel_button.pack_forget()
            gap = getattr(self, "px", lambda n: n)(10)
            self.open_button.configure(text="打开结果" if result else "打开导出目录")
            self.open_button.pack(side="left", padx=(gap, 0))
            if hasattr(self, "project_folder_button"):
                self.project_folder_button.pack(side="left", padx=(gap, 0))
            self.track.pack_forget()
            self.details.pack(fill="x", pady=(4, 0), before=self.actions)
            self._sync_result_badges(result)

        state = "disabled" if self.busy or not self.job else "normal"
        self.refresh_button.configure(state=state)
        self.import_button.configure(state=state)
        if hasattr(self, "save_button"):
            self.save_button.configure(state="disabled" if self.busy or not result else "normal")

    def launch(self, kind, value=None):
        if kind in ("refresh", "import") and self.job and self.job.get("jobdir") in getattr(self, "archiving_jobs", set()):
            self.notify_in_background("这批资料正在归档，请在保存完成后再补全。", level="warn")
            return
        if self.busy or self.closing:
            if not self.closing:
                if kind in ("range_begin", "range_finish") or self.active_kind in ("range_begin", "range_finish"):
                    self.notify_in_background("正在处理上一步范围选择，请等待起点提示后再标记终点。", level="warn")
                else:
                    self.notify_in_background("上一项导出正在处理中，请稍候或按 Ctrl+Alt+F10 取消。", level="warn")
            return
        self.busy = True
        self.active_kind = kind
        self.cancel.clear()
        self.bar["value"] = 0
        self.manual_button.configure(state="disabled")
        self.cache_button.configure(state="disabled")
        self.output_button.configure(state="disabled")
        if hasattr(self, "settings_button"):
            self.settings_button.configure(state="disabled")
        self.update_summary()
        if kind == "hover":
            self.note("正在读取悬停卡片，请短暂保持鼠标位置…")
            self.notify_in_background("正在读取悬停卡片，请短暂保持鼠标位置…", level="info", title="Ctrl+Alt+E 合并记录导出")
        else:
            self.note("正在后台处理…")

        def work():
            try:
                if kind == "range_begin":
                    ocr = self._get_ocr()
                    state = ordinary.begin(value, ocr)
                    self.events.put(("range_started", state))
                    return
                elif kind == "range_finish":
                    ocr = self._get_ocr()
                    data, parsed, source = ordinary.finish(value[0], value[1], ocr)
                    self.events.put(("range_consumed", None))
                    job = self.service.new_job(data, source)
                elif kind == "hover":
                    ocr = self._get_ocr()
                    data, parsed, source = hover_copy(value, ocr, self.cancel, home=self.service.home)
                    self.events.put(("status", "整卡已读取，前台已释放；正在后台导出…"))
                    job = self.service.new_job(data, source)
                elif kind == "manual":
                    data, parsed, seq = read_card(value)
                    self.events.put(("consume", seq))
                    job = self.service.new_job(data, {"source": "manual_fresh_clipboard", "clipboard_sequence": seq})
                else:
                    job = self.job
                self.events.put(("job", job))
                if kind == "import":
                    imported = self.service.import_originals(job, value, self.cancel)
                    self.events.put(("status", f"匹配原文件 {imported['accepted']} 个，忽略不匹配文件 {imported['ignored']} 个。"))
                result = self.service.run(job, self.cancel, lambda **kwargs: self.events.put(("progress", kwargs)))
                self.events.put(("done", (job, result)))
            except (Cancelled, AcquisitionError) as exc:
                self.events.put(("failed", str(exc)))
            except Exception as exc:
                self.events.put(("failed", str(exc)))

        threading.Thread(target=work, daemon=False).start()

    def manual(self, seq):
        if self.busy:
            return
        try:
            self.fresh.require(seq)
            # Consume before dispatch so a rapid second request cannot reuse the same object.
            self.fresh.consume(seq)
            self.launch("manual", seq)
        except AcquisitionError as exc:
            self.note(str(exc))
            self.headline.configure(fg=ui.ERROR)

    def refresh(self):
        if self.job and not self.busy:
            self.launch("refresh")

    def import_files(self):
        if self.busy or not self.job:
            return
        paths = filedialog.askopenfilenames(title="选择当前记录的原图或附件（可多选，按内容校验匹配）")
        if paths:
            self.launch("import", paths)

    def request_cancel(self):
        self.range_state = None
        if self.busy:
            self.cancel.set()
            self.note("正在取消；已导出的内容会保留。")

    def set_ordinary_account(self):
        if self.busy:
            return
        path = ask_directory(self.root, "选择当前账号目录（目录内应有 CacheMapping）", self.service.settings["cache_root"])
        if path:
            if not (Path(path) / "CacheMapping").is_dir():
                self.note("请选择包含 CacheMapping 的账号目录。")
                return
            self.service.settings["ordinary_account"] = path
            self.service.save_settings()
            self._sync_ordinary_badge()
            self.note("普通消息缓存账号已绑定，请在切换企业微信账号后重新选择。")

    def manage_orders(self):
        from .project_ui import show

        show(self)

    def open_settings(self):
        if not self.busy:
            from .project_ui import SettingsDialog

            SettingsDialog(self)

    def open_help(self):
        ui.open_help_dialog(self)

    def open_result(self):
        if self.job:
            self.service.resolve_archived_job(self.job)
        delivery = self.job.get("delivery_result", {}) if self.job else {}
        if delivery.get("path") and Path(delivery["path"]).exists():
            from .package import reveal_result

            reveal_result(delivery["path"])
            return
        folder = Path(self.job["result"]["folder"]) if self.job and self.job.get("result") else Path(self.service.settings["output"])
        if self.job and self.job.get("project_archive") and not folder.is_dir():
            self.note("项目目录已移动或不可访问，请在“保存与导出设置”中重新定位。")
            self.manage_orders()
            return
        folder.mkdir(parents=True, exist_ok=True)
        os.startfile(folder)

    def current_project_root(self) -> Path | None:
        """Resolve current job's archived project root, falling back to last used project."""
        from .projects import Projects

        store = Projects(self.service.home)
        prefs = store.read()
        projects = prefs.get("projects", {})
        if self.job and self.job.get("project_archive"):
            pid = self.job["project_archive"].get("project_id")
            if pid in projects:
                return Path(projects[pid]["root"])
        last_id = prefs.get("last_project")
        if last_id and last_id in projects:
            return Path(projects[last_id]["root"])
        return None

    def open_project_folder(self):
        root = self.current_project_root()
        if root is None:
            msg = "尚未关联任何项目文件夹；请先在“保存与导出设置”中选择或新建项目。"
            self.note(msg)
            self.headline.configure(fg=ui.WARN)
            return False
        if not root.is_dir():
            msg = f"项目文件夹不存在或已移动：{root}。请在“保存与导出设置”中重新定位。"
            self.note(msg)
            self.headline.configure(fg=ui.ERROR)
            return False
        try:
            os.startfile(root)
            return True
        except OSError as exc:
            msg = f"无法打开项目文件夹：{exc}"
            self.note(msg)
            self.headline.configure(fg=ui.ERROR)
            return False

    def set_cache(self):
        if not self.busy:
            path = ask_directory(self.root, "选择企业微信 WXWork 根目录", self.service.settings["cache_root"])
            if path:
                self.service.settings["cache_root"] = path
                self.service.save_settings()
                self.note("缓存位置已保存；只读取整卡对应的账号目录。")

    def set_output(self):
        if not self.busy:
            path = ask_directory(self.root, "选择本地导出位置", self.service.settings["output"])
            if path:
                self.service.settings["output"] = path
                self.service.save_settings()
                self.output_label.set(path)

    def _restore_buttons(self):
        self.manual_button.configure(state="normal")
        self.cache_button.configure(state="normal")
        self.output_button.configure(state="normal")
        if hasattr(self, "settings_button"):
            self.settings_button.configure(state="normal")

    def poll(self):
        try:
            self.drain_events()
        except Exception as exc:
            self.busy = False
            self.active_kind = None
            self._restore_buttons()
            self.update_summary()
            try:
                self.note("界面事件处理失败，可重试：" + str(exc))
            except Exception:
                pass
        finally:
            try:
                if self.root.winfo_exists():
                    self.root.after(60, self.poll)
            except tk.TclError:
                pass

    def drain_events(self):
        self.fresh.observe(clipboard.GetClipboardSequenceNumber())
        deadline = time.monotonic() + 0.012
        for _ in range(64):
            if time.monotonic() >= deadline:
                break
            try:
                kind, value = self.events.get_nowait()
            except queue.Empty:
                break
            if kind == "hover":
                self.launch("hover", value)
            elif kind == "manual":
                self.manual(value)
            elif kind == "cancel":
                self.request_cancel()
            elif kind == "range_begin":
                if self.busy:
                    self.notify_in_background("正在处理上一步，请稍候。", level="warn")
                    continue
                self.range_state = None
                if not self.service.settings.get("ordinary_account"):
                    msg = "普通消息账号尚未设置。请点击主窗口的“配置普通消息账号”选择账号目录。"
                    self.note(msg)
                    self.notify_in_background(msg, level="warn", title="普通消息区间导出")
                else:
                    self.launch(kind, value)
            elif kind == "range_finish":
                if self.busy:
                    self.notify_in_background("正在确认起点或导出，请等待成功提示。", level="warn")
                    continue
                if not self.range_state:
                    msg = "尚无已确认的起点。请悬停首条消息并按 Ctrl+Alt+F8。"
                    self.note(msg)
                    self.notify_in_background(msg, level="warn", title="普通消息区间导出")
                else:
                    self.launch(kind, (self.range_state, value))
            elif kind == "range_consumed":
                self.range_state = None
            elif kind == "range_started":
                self.busy = False
                self.active_kind = None
                self.range_state = None if self.cancel.is_set() else value
                self._restore_buttons()
                self.update_summary()
                message = "已取消范围选择。" if self.cancel.is_set() else "起点已确认。可正常滚动，悬停末条消息后按 Ctrl+Alt+F9。"
                self.note(message)
                self.notify_in_background(message, level="warn" if self.cancel.is_set() else "ok", title="普通消息区间导出")
            elif kind == "consume":
                self.fresh.consume(value)
            elif kind == "isolated":
                self._set_indicator("● " + value, ui.MUTED, ui.PAPER)
                self.note("最近一次导出" if self.job and self.job.get("result") else "等待导出")
            elif kind == "ready":
                self.hotkeys_ready = True
                self._set_indicator("● 已就绪", ui.SUCCESS, ui.SUCCESS_BG)
                self.note("最近一次导出" if self.job and self.job.get("result") else "等待导出")
                # Warm up LocalOCR quietly in background so first Ctrl+Alt+E is instant (~11ms).
                threading.Thread(target=self._warmup_ocr, daemon=True).start()
            elif kind in ("status", "error"):
                self.note(value)
                self.notify_in_background(value, level="error" if kind == "error" else "info")
                if kind == "error":
                    self._set_indicator("● 快捷键未启用", ui.ERROR, ui.ERROR_BG)
                    self.headline.configure(fg=ui.ERROR)
            elif kind == "job":
                self.job = value
            elif kind == "progress":
                self.bar["value"] = 100 * value["done"] / max(1, value["total"])
                self.status.set(value["label"])
            elif kind in ("done", "failed"):
                self.busy = False
                self.active_kind = None
                self._restore_buttons()
                if kind == "done":
                    self.job, result = value
                    self.bar["value"] = 100 if result["outcome"].startswith("completed") else self.bar["value"]
                    names = {
                        "completed": "导出完成",
                        "completed_with_missing": "导出完成，有待核对项",
                        "cancelled": "已取消，部分结果已保留",
                        "partial_error": "部分导出，详见清单",
                    }
                    label_text = (
                        "补全已停止，原导出结果保持完整。"
                        if result.get("previous_result_retained")
                        else names.get(result["outcome"], result["outcome"])
                    )
                    self.note(label_text)
                    if self.auto_open and not self.closing and result["outcome"].startswith("completed"):
                        try:
                            from .project_ui import show

                            show(self, self.job)
                        except Exception as exc:
                            self.note("资料已导出，但保存窗口未能打开：" + str(exc))
                            self.notify_in_background("资料已保留，可点击“保存与导出设置”重新打开保存窗口。", level="warn")
                else:
                    self.note(value)
                    self.headline.configure(fg=ui.ERROR)
                    self.notify_in_background(value, level="error", title="操作未完成")
                self.update_summary()
        if self.closing and not self.busy:
            self.hotkeys.close()
            self._close_ocr()
            self.root.destroy()
            return

    def _warmup_ocr(self):
        try:
            if not self.closing:
                self._get_ocr()
        except Exception:
            pass

    def close(self):
        self.closing = True
        self.request_cancel()


def run():
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    kernel.CreateMutexW.restype = wintypes.HANDLE
    suffix = hashlib.sha256(os.environ["WECOM_EXPORTER_HOME"].encode()).hexdigest()[:8] if "WECOM_EXPORTER_HOME" in os.environ else ""
    mutex = kernel.CreateMutexW(None, False, "Local\\WeComBulkExporter" + suffix)
    exists = ctypes.get_last_error() == 183
    running_marker = None
    root = tk.Tk()
    try:
        if exists:
            root.withdraw()
            messagebox.showinfo(f"{APP_NAME} 已启动", f"{APP_NAME} 已经在运行中，请直接使用快捷键。")
            return
        # Fixed non-exclusive marker mutex so Inno Setup detects any running instance,
        # including instances started with a custom WECOM_EXPORTER_HOME hash suffix.
        running_marker = kernel.CreateMutexW(None, False, "Local\\WeComDeskRunning")
        Application(root)
        root.mainloop()
    finally:
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        if running_marker:
            kernel.CloseHandle(running_marker)
        if mutex:
            kernel.CloseHandle(mutex)
