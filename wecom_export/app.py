"""Small Tk window plus RegisterHotKey; no injection or keyboard hooks."""
from __future__ import annotations
import ctypes
from ctypes import wintypes
import os
from pathlib import Path
import queue
import threading
import tkinter as tk
from tkinter import messagebox, ttk

from .exporter import Exporter
from .native import foreground_record


class Hotkeys:
    def __init__(self, events):
        self.events = events
        self.thread_id = None
        self.thread = threading.Thread(target=self.loop, daemon=True)
        self.thread.start()

    def loop(self):
        import win32api
        import win32gui
        self.thread_id = win32api.GetCurrentThreadId()
        user = ctypes.windll.user32
        registered = []
        try:
            for ident, key, code in ((1, "E", ord("E")), (2, "F10", 0x79)):
                if not user.RegisterHotKey(None, ident, 0x4000 | 0x0002 | 0x0001, code):
                    self.events.put(("error", f"Ctrl+Alt+{key} 已被占用；关闭占用程序后重新启动本工具。"))
                    return
                registered.append(ident)
            self.events.put(("status", "快捷键已就绪：Ctrl+Alt+E 导出，Ctrl+Alt+F10 取消"))
            while True:
                result, msg = win32gui.GetMessage(None, 0, 0)
                if not result:
                    break
                if msg[1] == 0x0312:
                    if msg[2] == 1:
                        try:
                            self.events.put(("export", foreground_record()))
                        except Exception as exc:
                            self.events.put(("status", str(exc)))
                    else:
                        self.events.put(("cancel", None))
        finally:
            for ident in registered:
                user.UnregisterHotKey(None, ident)

    def close(self):
        if self.thread_id:
            ctypes.windll.user32.PostThreadMessageW(self.thread_id, 0x0012, 0, 0)


class Application:
    def __init__(self, root, output):
        self.root, self.output = root, Path(output)
        self.events = queue.Queue()
        self.cancel = threading.Event()
        self.busy = False
        self.closing = False
        self.last_output = None
        root.title("企业微信合并记录导出 · 本地版")
        root.geometry("650x420")
        root.minsize(590, 370)
        root.configure(bg="#f4f5f6")
        style = ttk.Style()
        style.theme_use("vista")
        outer = ttk.Frame(root, padding=24)
        outer.pack(fill="both", expand=True)
        ttk.Label(outer, text="合并聊天记录导出", font=("Microsoft YaHei UI", 18, "bold")).pack(anchor="w")
        ttk.Label(outer, text="打开“转发消息详情”，按 Ctrl+Alt+E\nCtrl+Alt+F10 随时取消；导出期间请保持记录窗口前台。",
                  font=("Microsoft YaHei UI", 10), justify="left").pack(anchor="w", pady=(12, 8))
        ttk.Label(outer, text="正文、原图和附件优先使用原生复制。\n姓名和时间使用本地 OCR，导出后需对照截图核对。",
                  foreground="#755c30", justify="left").pack(anchor="w")
        buttons = ttk.Frame(outer)
        buttons.pack(fill="x", pady=16)
        self.start_button = ttk.Button(buttons, text="3 秒后导出前台记录", command=self.countdown)
        self.start_button.pack(side="left")
        ttk.Button(buttons, text="取消", command=self.request_cancel).pack(side="left", padx=8)
        ttk.Button(buttons, text="打开导出目录", command=self.open_directory).pack(side="right")
        self.status = tk.StringVar(value="正在注册快捷键…")
        ttk.Label(outer, textvariable=self.status, wraplength=590).pack(anchor="w", fill="x")
        self.bar = ttk.Progressbar(outer, mode="indeterminate")
        self.bar.pack(fill="x", pady=10)
        self.log = tk.Text(outer, height=5, wrap="word", borderwidth=0, bg="#f4f5f6", font=("Microsoft YaHei UI", 9))
        self.log.pack(fill="both", expand=True)
        self.log.configure(state="disabled")
        ttk.Label(outer, text=f"本地保存：{self.output}", foreground="#6d747c").pack(anchor="w", pady=(8, 0))
        root.protocol("WM_DELETE_WINDOW", self.close)
        self.hotkeys = Hotkeys(self.events)
        root.after(100, self.poll)

    def note(self, value):
        self.status.set(value)
        self.log.configure(state="normal")
        self.log.insert("end", value + "\n")
        if int(self.log.index("end-1c").split(".")[0]) > 100:
            self.log.delete("1.0", "20.0")
        self.log.see("end")
        self.log.configure(state="disabled")

    def countdown(self, count=3):
        if self.busy:
            return
        self.start_button.configure(state="disabled")
        if count:
            self.note(f"{count} 秒后开始，请切换到要导出的合并记录窗口…")
            self.root.after(1000, lambda: self.countdown(count - 1))
        else:
            try:
                self.start(foreground_record())
            except Exception as exc:
                self.note(str(exc))
                self.start_button.configure(state="normal")

    def start(self, hwnd):
        if self.busy or self.closing:
            return
        self.busy = True
        self.cancel.clear()
        self.bar.start(12)
        self.start_button.configure(state="disabled")
        self.note("开始导出。请勿切换窗口、移动鼠标或调整记录窗口大小。")
        def work():
            import comtypes
            comtypes.CoInitializeEx(0)
            try:
                path, report = Exporter(self.output, progress=lambda text: self.events.put(("status", text)), cancel=self.cancel).run(hwnd)
                self.events.put(("done", (path, report)))
            except Exception as exc:
                self.events.put(("failed", str(exc)))
            finally:
                comtypes.CoUninitialize()
        threading.Thread(target=work, daemon=False).start()

    def request_cancel(self):
        if self.busy:
            self.cancel.set()
            self.note("正在取消；保留已经导出的内容…")

    def open_directory(self):
        path = self.last_output or self.output
        path.mkdir(parents=True, exist_ok=True)
        os.startfile(path)

    def poll(self):
        while True:
            try:
                kind, value = self.events.get_nowait()
            except queue.Empty:
                break
            if kind == "export":
                self.start(value)
            elif kind == "cancel":
                self.request_cancel()
            elif kind in ("status", "error"):
                self.note(value)
            elif kind in ("done", "failed"):
                self.busy = False
                self.bar.stop()
                self.start_button.configure(state="normal")
                if kind == "done":
                    self.last_output = value[0]
                    counts = value[1]["counts"]
                    self.note(f"{value[1]['outcome']}：{counts['messages']} 条消息，{counts['assets_success']} 个原文件。请查看清单与核对提示。")
                else:
                    self.note("导出失败：" + value)
        if self.closing and not self.busy:
            self.hotkeys.close()
            self.root.destroy()
            return
        self.root.after(100, self.poll)

    def close(self):
        self.closing = True
        self.request_cancel()


def run(output):
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    kernel.CreateMutexW.restype = wintypes.HANDLE
    mutex = kernel.CreateMutexW(None, False, "Local\\WeComForwardExporter")
    already_running = ctypes.get_last_error() == 183
    root = tk.Tk()
    try:
        if already_running:
            root.withdraw()
            messagebox.showinfo("工具已启动", "本地导出工具已在运行。请直接使用 Ctrl+Alt+E。")
            return
        Application(root, output)
        root.mainloop()
    finally:
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        if mutex:
            kernel.CloseHandle(mutex)
