"""Unified post-export save flow with modern Windows desktop styling, zero-scroll dual columns and centered dialogs."""
import copy
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import queue
import threading
import tkinter as tk
from tkinter import ttk
import uuid

from . import ui
from .native_dialogs import ask_directory
from .projects import DATA_DIR, Projects


STATES = {
    "saved": "资料已保存",
    "rejected": "资料已保存，发送被拒绝",
    "uncertain": "发送结果待核对",
    "accepted": "Orca 已接收",
    "processed": "主理人已处理",
}


def result_counts(job):
    result = job["result"]
    folder = Path(result["folder"])
    if not (folder / "manifest.json").is_file():
        return (
            {"messages": result["counts"]["messages"], "pictures": 0, "attachments": 0, "missing": 0, "unavailable": 0},
            "资料目录不可访问，请重新定位原项目。",
            True,
        )
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf8"))
    assets = {}

    def visit(rows):
        for m in rows:
            for a in m.get("assets", []):
                if a.get("status") == "success" and a.get("path"):
                    assets[a["path"]] = a
            visit(m.get("children", []))

    visit(manifest.get("messages", []))
    pictures = sum(
        a.get("kind") == "image" or Path(p).suffix.lower() in (".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp")
        for p, a in assets.items()
    )
    missing_cnt = len(result.get("missing", []))
    unavail_cnt = result["counts"].get("messages_unavailable", 0)
    stats = {
        "messages": result["counts"]["messages"],
        "pictures": pictures,
        "attachments": len(assets) - pictures,
        "missing": missing_cnt,
        "unavailable": unavail_cnt,
    }
    if missing_cnt or unavail_cnt:
        review = f"缺失资源 {missing_cnt} 项 · 待核对消息 {unavail_cnt} 条"
        return stats, review, True
    return stats, "全部消息与已校验资源完整", False


class ResultDialog:
    def __init__(self, app, job):
        self.app = app
        self.job = copy.deepcopy(job)
        orca_bot = app.service.settings.get("orca_bot_name", "")
        self.store = Projects(app.service.home, orca_bot_name=orca_bot)
        app.service.resolve_archived_job(self.job)
        self.source = Path(self.job["result"]["folder"])
        self.project_id = None
        self.batch_id = None
        self.manifest_sha = (
            hashlib.sha256((self.source / "manifest.json").read_bytes()).hexdigest()
            if (self.source / "manifest.json").is_file()
            else None
        )
        self.unarchived_copy = app.service.home / "exports" / ("未归档-" + uuid.uuid4().hex[:12])
        self.busy = False
        self.events = queue.Queue()
        self.polls = 0
        self.controls = []
        self._poll_after_id = None
        self._sync_after_id = None

        self.win = tk.Toplevel(app.root)
        if hasattr(app, "_active_result_dialogs"):
            app._active_result_dialogs.append(self)
        self.win.title("导出结果与保存")
        self.win.configure(bg=ui.CANVAS)
        self.scale = ui.ui_scale(app.root)
        self.px = lambda n: round(n * self.scale)

        max_w = app.root.winfo_screenwidth() - 60
        max_h = app.root.winfo_screenheight() - 80
        init_w = min(self.px(900), max_w)
        init_h = min(self.px(570), max_h)
        self.win.minsize(min(self.px(760), max_w), min(self.px(480), max_h))

        # 1. Compact Header Banner with Semantic Count Badges
        header_wrap = tk.Frame(self.win, bg=ui.PAPER)
        header_wrap.pack(fill="x")
        header = tk.Frame(header_wrap, bg=ui.SKY)
        header.pack(fill="x")
        tk.Frame(header_wrap, bg=ui.SKY_BORDER, height=1).pack(fill="x")
        content = tk.Frame(header, bg=ui.SKY)
        content.pack(fill="x", padx=self.px(24), pady=self.px(12))

        art = getattr(app.root, "small_illustration", None) or getattr(app.root, "illustration", None)
        if art is not None:
            tk.Label(content, image=art, bg=ui.SKY).pack(side="right", padx=(self.px(12), 0))

        self.label(content, "资料已导出", 19, True).pack(anchor="w")
        stats, review, has_warn = result_counts(self.job)
        badge_row = tk.Frame(content, bg=ui.SKY)
        badge_row.pack(anchor="w", pady=(self.px(6), 0))
        for text, fg, bg in (
            (f"{stats['messages']} 条消息", ui.INK, ui.PAPER),
            (f"{stats['pictures']} 张图片", ui.SUB_INK, ui.PAPER),
            (f"{stats['attachments']} 个附件", ui.SUB_INK, ui.PAPER),
            (("⚠ " if has_warn else "✓ ") + review, ui.WARN if has_warn else ui.SUCCESS, ui.WARN_BG if has_warn else ui.SUCCESS_BG),
        ):
            box, _ = ui.pill_badge(badge_row, text, fg=fg, bg=bg, px=self.px, bold=text.startswith(("⚠", "✓")))
            box.pack(side="left", padx=(0, self.px(6)))

        # 2. Fixed Bottom Status Bar + Action Footer (NEVER hidden below scroll)
        footer_wrap = tk.Frame(self.win, bg=ui.PAPER)
        footer_wrap.pack(side="bottom", fill="x")
        tk.Frame(footer_wrap, bg=ui.LINE, height=1).pack(fill="x")

        self.status_bar = tk.Frame(footer_wrap, bg=ui.SURFACE)
        self.status_bar.pack(fill="x")
        self.status = tk.StringVar()
        self.status_label = self.label(
            self.status_bar,
            textvariable=self.status,
            size=12,
            color=ui.MUTED,
            wraplength=init_w - self.px(48),
        )
        self.status_label.pack(fill="x", padx=self.px(24), pady=self.px(8))
        self.set_status(
            "关闭窗口也会保留已导出的原始资料。" if self.source.is_dir() else "资料目录已移动或不可访问，请重新定位项目。",
            "muted" if self.source.is_dir() else "error",
        )

        actions = tk.Frame(footer_wrap, bg=ui.PAPER)
        actions.pack(fill="x", padx=self.px(24), pady=self.px(12))
        self.confirm = self.button(actions, "确认保存", self.confirm_save, "Primary", side="right")
        self.button(actions, "预览资料", self.preview, "Plain", side="left")
        self.sync_button = self.button(actions, "核对接收状态", self.sync, "Link", side="left")
        self.sync_button.pack_forget()
        self.activity = ttk.Progressbar(actions, mode="indeterminate", length=self.px(84), style="Slim.Horizontal.TProgressbar")

        # 3. Main Two-Column Card Body
        self.scroll = ui.ScrollBody(self.win, ui.CANVAS)
        self.scroll.pack(fill="both", expand=True, padx=self.px(20), pady=(self.px(12), self.px(10)))
        body = self.scroll.body
        body.columnconfigure(0, weight=54, uniform="cols")
        body.columnconfigure(1, weight=46, uniform="cols")

        # --- Left Card: Destination & Project Archive ---
        left_card = tk.Frame(body, bg=ui.PAPER, highlightthickness=1, highlightbackground=ui.LINE)
        left_card.grid(row=0, column=0, sticky="nsew", padx=(0, self.px(7)))
        left_col = tk.Frame(left_card, bg=ui.PAPER)
        left_col.pack(fill="both", expand=True, padx=self.px(16), pady=self.px(14))

        self.label(left_col, "1. 保存到哪里", 14, True).pack(anchor="w", pady=(0, self.px(6)))

        prefs = self.store.read()
        self.recent = self.store.recent()
        last = prefs.get("last_project")
        self.last = next((p for p in self.recent if p["id"] == last), None)
        self.mode = tk.StringVar(value="last" if self.last else "none")

        options = []
        if self.last:
            options.append(("last", "追加至上次项目：" + self.last["name"]))
        options.extend(
            [
                ("other", "选择其他已有项目文件夹"),
                ("new", "创建新项目文件夹"),
                ("none", "仅导出，不归档到项目"),
            ]
        )
        for value, text in options:
            radio = ttk.Radiobutton(
                left_col,
                text="  " + text,
                value=value,
                variable=self.mode,
                style="ModernPaper.TRadiobutton",
                command=self.changed,
                cursor="hand2",
            )
            radio.pack(anchor="w")
            self.controls.append(radio)

        # Dynamic Sub-form Area
        self.form = tk.Frame(left_col, bg=ui.SURFACE, highlightthickness=1, highlightbackground=ui.LINE)
        self.form.pack(fill="x", pady=(self.px(8), 0))
        self.other = tk.StringVar()
        self.parent = tk.StringVar()
        self.name = tk.StringVar()

        self.last_form = tk.Frame(self.form, bg=ui.SURFACE)
        if self.last:
            self.last_path = tk.StringVar(value=self.last["root"])
            self.label(self.last_form, "已关联项目根目录", 11, color=ui.MUTED).pack(anchor="w")
            self.label(self.last_form, textvariable=self.last_path, size=12, color=ui.INK, wraplength=self.px(400)).pack(
                fill="x", pady=(self.px(2), self.px(4))
            )
            last_btns = tk.Frame(self.last_form, bg=ui.SURFACE)
            last_btns.pack(fill="x")
            self.button(last_btns, "打开项目文件夹", self.open_project_folder, "SurfaceLink", side="left", gap=0)
            self.button(last_btns, "重新定位原项目…", self.relocate, "SurfaceLink", side="left", gap=6)

        self.other_form = tk.Frame(self.form, bg=ui.SURFACE)
        row_o1 = tk.Frame(self.other_form, bg=ui.SURFACE)
        row_o1.pack(fill="x")
        self.entry(row_o1, self.other).pack(side="left", fill="x", expand=True)
        self.button(row_o1, "浏览…", self.choose_other, "Plain")
        if self.recent:
            self.recent_choice = ttk.Combobox(
                self.other_form,
                state="readonly",
                style="Modern.TCombobox",
                values=[p["name"] + "  —  " + p["root"] for p in self.recent],
            )
            self.recent_choice.pack(fill="x", pady=(self.px(6), 0))
            self.controls.append(self.recent_choice)
            self.recent_choice.bind(
                "<<ComboboxSelected>>",
                lambda _e: (self.other.set(self.recent[self.recent_choice.current()]["root"]), self.changed()),
            )
        other_btns = tk.Frame(self.other_form, bg=ui.SURFACE)
        other_btns.pack(fill="x", pady=(self.px(2), 0))
        self.button(other_btns, "打开项目文件夹", self.open_project_folder, "SurfaceLink", side="left", gap=0)
        if self.recent:
            self.button(other_btns, "重新定位所选项目…", self.relocate_other, "SurfaceLink", side="left", gap=6)

        self.new_form = tk.Frame(self.form, bg=ui.SURFACE)
        row_n1 = tk.Frame(self.new_form, bg=ui.SURFACE)
        row_n1.pack(fill="x")
        self.entry(row_n1, self.parent).pack(side="left", fill="x", expand=True)
        self.button(row_n1, "父目录…", self.choose_parent, "Plain")
        row_n2 = tk.Frame(self.new_form, bg=ui.SURFACE)
        row_n2.pack(fill="x", pady=(self.px(6), 0))
        self.label(row_n2, "项目名", 12, color=ui.MUTED).pack(side="left", padx=(0, self.px(8)))
        self.entry(row_n2, self.name).pack(side="left", fill="x", expand=True)

        self.none_form = tk.Frame(self.form, bg=ui.SURFACE)
        self.label(
            self.none_form,
            "保留在默认导出目录，不创建项目批次或项目索引。",
            12,
            color=ui.MUTED,
            wraplength=self.px(400),
        ).pack(anchor="w")

        # Actual Target Preview Box with Copy Path button
        target_box = tk.Frame(left_col, bg=ui.PAPER)
        target_box.pack(fill="x", pady=(self.px(10), 0))
        t_head = tk.Frame(target_box, bg=ui.PAPER)
        t_head.pack(fill="x")
        self.label(t_head, "实际保存路径", 11, color=ui.MUTED).pack(side="left")
        ttk.Button(t_head, text="复制路径", style="Link.TButton", command=self.copy_target_path, cursor="hand2").pack(
            side="right"
        )
        self.target = tk.StringVar()
        self.target_label = self.label(
            target_box, textvariable=self.target, size=12, color=ui.INK, wraplength=self.px(410)
        )
        self.target_label.pack(fill="x", pady=(self.px(2), 0))

        # --- Right Card: Export Format & Delivery Options (100% above the fold) ---
        right_card = tk.Frame(body, bg=ui.PAPER, highlightthickness=1, highlightbackground=ui.LINE)
        right_card.grid(row=0, column=1, sticky="nsew", padx=(self.px(7), 0))
        opt_inner = tk.Frame(right_card, bg=ui.PAPER)
        opt_inner.pack(fill="both", expand=True, padx=self.px(16), pady=self.px(14))

        self.label(opt_inner, "2. 导出格式与交付选项", 14, True).pack(anchor="w", pady=(0, self.px(8)))

        self.ai_mode = tk.BooleanVar(value=app.service.settings.get("export_ai", False))
        self.zip_enabled = tk.BooleanVar(value=app.service.settings.get("export_zip", False))
        self.open_after = tk.BooleanVar(value=app.service.settings.get("open_after_save", True))
        self.package_kind = tk.StringVar(value="zip" if self.zip_enabled.get() else "folder")
        self.package_output = tk.StringVar(value="")
        self.package_path = None
        self.delivery_id = uuid.uuid4().hex[:8]
        self.delivery_cache = {}
        self.canonical_target = tk.StringVar()

        for title_text, desc_text, variable, style_name in (
            ("  AI 专用资料包", "附阅读入口与校验，去掉冗余报告，保留完整正文与原文件", self.ai_mode, "ModernPaperBold.TCheckbutton"),
            ("  压缩为 ZIP 文件", "确认保存时打包并做 CRC + SHA256 校验，便于分享", self.zip_enabled, "ModernPaperBold.TCheckbutton"),
            ("  保存成功后自动打开位置", "在资源管理器中定位文件夹或 ZIP 压缩包", self.open_after, "ModernPaper.TCheckbutton"),
        ):
            w = ttk.Checkbutton(
                opt_inner,
                text=title_text,
                variable=variable,
                style=style_name,
                command=self.update_options,
                cursor="hand2",
            )
            w.pack(anchor="w")
            self.controls.append(w)
            self.label(opt_inner, desc_text, 11, color=ui.MUTED, wraplength=self.px(330)).pack(
                anchor="w", padx=(self.px(25), 0), pady=(0, self.px(8))
            )

        # Delivery Output Sub-card
        pkg_box = tk.Frame(opt_inner, bg=ui.SURFACE, highlightthickness=1, highlightbackground=ui.LINE)
        pkg_box.pack(fill="x", pady=(self.px(2), 0))
        pkg_in = tk.Frame(pkg_box, bg=ui.SURFACE)
        pkg_in.pack(fill="x", padx=self.px(12), pady=self.px(9))
        self.choice_hint = tk.StringVar()
        self.label(pkg_in, textvariable=self.choice_hint, size=11, color=ui.SUB_INK, wraplength=self.px(330)).pack(fill="x")
        pkg_row = tk.Frame(pkg_in, bg=ui.SURFACE)
        pkg_row.pack(fill="x", pady=(self.px(4), 0))
        self.pkg_btn = self.button(pkg_row, "另选资料包位置…", self.choose_package_output, "SurfaceLink", side="left", gap=0)
        self.pkg_reset_btn = self.button(pkg_row, "恢复默认位置", self.reset_package_output, "SurfaceLink", side="left", gap=6)
        self.pkg_reset_btn.pack_forget()

        # Optional Orca integration (hidden by default unless enabled or project already has binding)
        has_existing_binding = any(p.get("binding") for p in self.recent)
        self.orca_visible = bool(app.service.settings.get("orca_enabled") or has_existing_binding)
        self.check = tk.BooleanVar(value=bool(prefs.get("send_checked", False)) if self.orca_visible else False)
        self.previous_check = self.check.get()
        self.was_none = False
        bot_label = orca_bot or "未配置 Bot"
        self.send_check = ttk.Checkbutton(
            opt_inner,
            text=f"  同时发送至 Orca · {bot_label}",
            variable=self.check,
            style="ModernPaper.TCheckbutton",
            command=self.update_button,
            cursor="hand2",
        )
        if self.orca_visible:
            tk.Frame(opt_inner, bg=ui.LINE, height=1).pack(fill="x", pady=(self.px(10), self.px(8)))
            self.send_check.pack(anchor="w")
            self.controls.append(self.send_check)

        for value in (self.other, self.parent, self.name):
            value.trace_add("write", lambda *_: self.changed())

        def sync_wraps(event):
            if event.widget is self.win:
                self.status_label.configure(wraplength=max(260, event.width - self.px(48)))
                col_w = max(220, int((event.width - self.px(90)) * 0.50))
                self.target_label.configure(wraplength=col_w)

        self.win.bind("<Configure>", sync_wraps)
        self.win.bind("<Escape>", lambda _e: self.close() if not self.busy else None)
        self.win.protocol("WM_DELETE_WINDOW", self.close)
        self.win.bind("<Destroy>", self._on_win_destroy, add="+")
        self.changed()

        # Fit exact height so all controls are visible without scrolling, then center on parent
        self.win.update_idletasks()
        needed_h = header_wrap.winfo_reqheight() + body.winfo_reqheight() + footer_wrap.winfo_reqheight() + self.px(32)
        final_h = min(max(init_h, needed_h), max_h)
        ui.center_window(self.win, app.root, init_w, final_h)

        self._poll_after_id = self.win.after(60, self.poll)
        self.win.lift()
        self.win.focus_force()

    def copy_target_path(self):
        value = self.target.get()
        if value and not value.startswith("请选择"):
            try:
                self.win.clipboard_clear()
                self.win.clipboard_append(value)
                self.set_status("已复制目标路径到剪贴板。", "ok")
            except tk.TclError as exc:
                self.set_status(f"无法复制路径到剪贴板：{exc}", "warn")

    def reset_package_output(self):
        self.package_output.set("")
        self.update_options()

    def set_status(self, text, level="muted"):
        palette = {
            "muted": ("ℹ ", ui.MUTED, ui.SURFACE),
            "ok": ("✓ ", ui.SUCCESS, ui.SUCCESS_BG),
            "warn": ("⚠ ", ui.WARN, ui.WARN_BG),
            "error": ("✕ ", ui.ERROR, ui.ERROR_BG),
        }
        prefix, fg, bg = palette.get(level, ("ℹ ", ui.MUTED, ui.SURFACE))
        self.status.set(prefix + text)
        self.status_bar.configure(bg=bg)
        self.status_label.configure(fg=fg, bg=bg)

    def label(self, parent, text="", size=13, bold=False, color=ui.INK, **kwargs):
        return tk.Label(
            parent,
            text=text,
            font=(ui.FONT, -self.px(size), "bold" if bold else "normal"),
            fg=color,
            bg=parent["bg"],
            anchor="w",
            justify="left",
            padx=0,
            pady=0,
            **kwargs,
        )

    def entry(self, parent, variable):
        w = ttk.Entry(parent, textvariable=variable, style="Modern.TEntry")
        self.controls.append(w)
        return w

    def button(self, parent, text, command, style, side="right", gap=6):
        w = ttk.Button(parent, text=text, command=command, style=style + ".TButton", cursor="hand2")
        w.pack(side=side, padx=(self.px(gap) if side == "right" else 0, self.px(gap) if side == "left" else 0))
        self.controls.append(w)
        return w

    def changed(self):
        if self.busy:
            return
        self.project_id = None
        self.batch_id = None
        mode = self.mode.get()
        for form in (self.last_form, self.other_form, self.new_form, self.none_form):
            form.pack_forget()
        active_form = {"last": self.last_form, "other": self.other_form, "new": self.new_form, "none": self.none_form}[mode]
        active_form.pack(fill="x", padx=self.px(12), pady=self.px(10))

        if mode == "none":
            if not self.was_none:
                self.previous_check = self.check.get()
            self.check.set(False)
            if self.orca_visible:
                self.send_check.configure(state="disabled")
            self.was_none = True
            self.target.set(str(self.unarchived_copy if self.job.get("archived_snapshot") == str(self.source) else self.source))
        else:
            if self.was_none and self.orca_visible:
                self.check.set(self.previous_check)
            self.was_none = False
            if self.orca_visible:
                self.send_check.configure(state="normal")
            if mode == "last" and self.last:
                root = Path(self.last["root"])
            elif mode == "other" and self.other.get():
                root = Path(self.other.get())
            elif mode == "new" and self.parent.get() and self.name.get().strip():
                root = Path(self.parent.get()) / self.name.get().strip()
            else:
                root = None
            if root:
                raw_root = str(root)
                is_unc = raw_root.startswith(("\\\\", "//"))
                if not is_unc:
                    try:
                        root = Path(os.path.abspath(os.path.expanduser(raw_root)))
                    except OSError:
                        root = None
            if root:
                raw_root = str(root)
                is_unc = raw_root.startswith(("\\\\", "//"))
                project = next((p for p in self.recent if os.path.normcase(p["root"]) == os.path.normcase(raw_root)), None)
                sequence = max([b["sequence"] for b in project["batches"]] + [0]) + 1 if project else 1
                if not is_unc:
                    try:
                        while (root / DATA_DIR / f"{sequence:03d}_资料").exists():
                            sequence += 1
                    except OSError:
                        pass
                existing = next((b for b in project["batches"] if self.source == root / DATA_DIR / b["name"]), None) if project else None
                self.target.set(str(root / DATA_DIR / (existing["name"] if existing else f"{sequence:03d}_资料")))
            else:
                self.target.set("请选择项目目录，或选择父目录并填写项目名称。")
            if mode == "last" and root and not str(root).startswith(("\\\\", "//")):
                try:
                    if not root.is_dir():
                        self.set_status("上次项目目录不存在或不可访问，请重新定位或选择其他项目。", "warn")
                except OSError:
                    self.set_status("上次项目目录不可访问，请重新定位或选择其他项目。", "warn")
        self.canonical_target.set(self.target.get())
        self.update_options()

    def delivery_plan(self, source):
        if not (self.ai_mode.get() or self.zip_enabled.get()):
            return str(source)
        output = Path(self.package_output.get()) if self.package_output.get() else Path(source).parent / "资料包"
        name = ("AI资料包-" if self.ai_mode.get() else "完整资料-") + self.delivery_id
        return str(output / (name + (".zip" if self.zip_enabled.get() else "")))

    def update_options(self):
        self.package_kind.set("zip" if self.zip_enabled.get() else "folder")
        custom = self.package_output.get()
        if custom:
            self.pkg_reset_btn.pack(side="left", padx=(self.px(6), 0))
        else:
            self.pkg_reset_btn.pack_forget()
        if self.ai_mode.get():
            extra = f"输出目录：{custom}" if custom else "默认保存在目标同级「资料包」目录"
            self.choice_hint.set("交付模式：AI 专用资料包 · " + extra)
        elif self.zip_enabled.get():
            extra = f"输出目录：{custom}" if custom else "默认保存在目标同级「资料包」目录"
            self.choice_hint.set("交付模式：完整资料 ZIP · " + extra)
        else:
            self.choice_hint.set("交付模式：完整导出文件夹（勾选 AI 资料包或 ZIP 后可自定义输出位置）")
        base = self.canonical_target.get()
        if base and (self.mode.get() == "none" or base not in ("请选择项目目录，或选择父目录并填写项目名称。",)):
            self.target.set(self.delivery_plan(base))
        self.update_button()

    def update_button(self):
        if self.check.get() and self.mode.get() != "none":
            self.confirm.configure(text="保存并发送")
        elif self.zip_enabled.get():
            self.confirm.configure(text="确认保存 ZIP")
        elif self.ai_mode.get():
            self.confirm.configure(text="保存 AI 资料包")
        else:
            self.confirm.configure(text="确认保存")

    def choose_other(self):
        value = self.pick("选择实际制作项目文件夹")
        if value:
            self.other.set(value)

    def choose_parent(self):
        value = self.pick("选择新项目的父目录")
        if value:
            self.parent.set(value)

    def relocate(self):
        if not self.last:
            return
        value = self.pick("重新定位原项目（保留客户资料身份标记）")
        if value:
            self.run("relocated_last", lambda: self.store.relocate(self.last["id"], value))

    def relocate_other(self):
        index = self.recent_choice.current()
        if index < 0:
            self.set_status("请先在最近项目列表中选择需要重新定位的项目。", "warn")
            return
        project = self.recent[index]
        value = self.pick("重新定位原项目目录")
        if value:
            self.run("relocated_other", lambda: self.store.relocate(project["id"], value))

    def pick(self, title):
        try:
            return ask_directory(self.win, title)
        except Exception as exc:
            self.set_status("无法打开文件夹选择器：" + str(exc) + "。也可在路径框输入已有目录。", "error")
            return ""

    def choose_package_output(self):
        value = self.pick("选择资料包输出目录")
        if value:
            self.package_output.set(value)
            self.update_options()

    def open_project_folder(self):
        mode = self.mode.get()
        if mode == "last" and self.last:
            target = Path(self.last["root"])
        elif mode == "other" and self.other.get().strip():
            target = Path(os.path.abspath(os.path.expanduser(self.other.get().strip())))
        elif mode == "new" and self.parent.get().strip() and self.name.get().strip():
            target = Path(os.path.abspath(os.path.expanduser(self.parent.get().strip()))) / self.name.get().strip()
        else:
            self.set_status("请先选择一个有效的项目文件夹。", "warn")
            return False
        if not target.is_dir():
            self.set_status(f"项目文件夹不存在或路径已失效：{target}。请检查目录或点击「重新定位」。", "error")
            return False
        try:
            os.startfile(target)
            return True
        except OSError as exc:
            self.set_status(f"无法打开项目文件夹：{exc}", "error")
            return False

    def preview(self):
        try:
            if self.package_path and Path(self.package_path).exists():
                os.startfile(self.package_path)
            elif self.source.is_dir():
                os.startfile(self.source)
            else:
                self.set_status("资料目录不存在，请检查项目是否已移动。", "error")
        except OSError as exc:
            self.set_status(f"无法打开资料目录：{exc}", "error")

    def run(self, kind, function):
        if self.busy:
            return
        if kind in ("saved", "export_only", "packaged", "delivered") and self.job.get("jobdir") in getattr(
            self.app, "archiving_jobs", set()
        ):
            self.set_status("另一个窗口正在保存这批资料，请等待完成后使用最新结果。", "warn")
            return
        self.busy = True
        self.confirm.configure(state="disabled")
        self.activity.pack(side="left", padx=8)
        self.activity.start(15)
        if not hasattr(self.app, "archiving_jobs"):
            self.app.archiving_jobs = set()
        if kind in ("saved", "export_only", "packaged", "delivered"):
            self.app.archiving_jobs.add(self.job.get("jobdir"))
        for control in self.controls:
            control.configure(state="disabled")
        self.set_status(
            "正在校验并保存资料…" if kind in ("saved", "export_only", "packaged", "delivered") else "正在提交或核对 Orca 回执…",
            "muted",
        )

        def worker():
            try:
                self.events.put((kind, function(), None))
            except Exception as exc:
                self.events.put((kind, None, str(exc)))

        threading.Thread(target=worker, daemon=False).start()

    def confirm_save(self):
        if self.busy:
            return
        if self.app.busy and self.app.job and self.app.job.get("jobdir") == self.job.get("jobdir"):
            self.set_status("当前资料正在导出或补全，请等待完成后使用最新结果保存。", "warn")
            return
        manifest = self.source / "manifest.json"
        if not manifest.is_file():
            self.set_status("资料目录不存在，请重新定位项目或从主界面打开最新结果。", "error")
            return
        mode = self.mode.get()
        send = self.check.get()
        self.requested_send = bool(send and mode != "none")
        self.requested_options = {
            "ai": self.ai_mode.get(),
            "zip": self.zip_enabled.get(),
            "open": self.open_after.get(),
            "output": self.package_output.get(),
        }
        if mode == "none":

            def keep():
                if self.manifest_sha and hashlib.sha256(manifest.read_bytes()).hexdigest() != self.manifest_sha:
                    raise ValueError("资料已更新，请重新打开最新保存窗口。")
                if self.job.get("archived_snapshot") == str(self.source):
                    return self.app.service.make_working_copy(self.job, self.unarchived_copy)
                return str(self.source)

            self.run("export_only", keep)
            return

        selected = self.other.get()
        parent = self.parent.get()
        name = self.name.get()
        if mode == "other" and not selected:
            self.set_status("请选择已有项目文件夹。", "warn")
            return
        if mode == "new" and (not parent or not name.strip()):
            self.set_status("请选择父目录并输入项目名称。", "warn")
            return
        last_id = self.last["id"] if self.last else None
        source = self.source
        acquisition = self.job.get("acquisition", {})
        source_kind = acquisition.get("source", "saved_snapshot")
        if source_kind == "manual_fresh_clipboard" and acquisition.get("content_kind"):
            source_kind = acquisition["content_kind"] + "_manual_clipboard"
        self.requested_send = send

        def work():
            if self.manifest_sha and hashlib.sha256(manifest.read_bytes()).hexdigest() != self.manifest_sha:
                raise ValueError("资料已被更新，请关闭此窗口，从主界面打开最新结果保存。")
            if self.project_id:
                project = self.store.get(self.project_id)
            elif mode == "last":
                project = self.store.get(last_id)
            else:
                project = self.store.register(selected if mode == "other" else parent, create_name=name if mode == "new" else None)
            batch = self.store.archive(project["id"], source, source_kind, send_checked=send)
            target = self.store.batch_folder(project["id"], batch)
            self.job["project_archive"] = {"project_id": project["id"], "batch_id": batch["id"]}
            self.app.service.release_archived_staging(self.job, target)
            return project["id"], batch["id"], str(target)

        self.run("saved", work)

    def finish_delivery(self):
        from .package import build_package, build_standard_zip, material_files, sha

        source = self.source
        options = dict(self.requested_options)
        output = Path(options["output"]) if options["output"] else source.parent / "资料包"
        name = ("AI资料包-" if options["ai"] else "完整资料-") + self.delivery_id

        def work():
            signature = (str(source), sha(source / "manifest.json"), options["ai"], options["zip"], str(output))
            existing = self.delivery_cache.get(signature)
            if existing and Path(existing).exists():
                if Path(existing).is_file():
                    if sha(Path(existing)) != self.delivery_cache.get((signature, "zip_sha")):
                        raise ValueError("之前生成的ZIP已被修改，请重新打开保存窗口导出。")
                else:
                    material_files(existing)
                return existing
            if options["ai"]:
                result = build_package(source, output, "zip" if options["zip"] else "folder", name=name)
            elif options["zip"]:
                result = build_standard_zip(source, output, name=name)
            else:
                material_files(source)
                result = str(source)
            self.delivery_cache[signature] = result
            if Path(result).is_file():
                self.delivery_cache[(signature, "zip_sha")] = sha(Path(result))
            return result

        self.run("delivered", work)

    def after_project_delivery(self):
        if not self.project_id or self.mode.get() == "none":
            return
        if self.requested_send:
            pending = self.store.pending(self.project_id)
            if not pending:
                project = self.store.get(self.project_id)
                if any(b["delivery"] == "uncertain" for b in project["batches"]):
                    self.set_status("资料已保存。存在发送结果未知的通知，正在核对，不会重新发送。", "warn")
                    self.sync(self.project_id)
                else:
                    self.set_status("资料已保存。当前项目没有未发送批次，未重复发送。", "ok")
            elif any(b["id"] != self.batch_id for b in pending):
                PendingDialog(self, pending)
            else:
                self.send_selected([b["id"] for b in pending])
        elif self.store.get(self.project_id).get("binding"):
            self.sync(self.project_id)

    def send_selected(self, ids):
        if not ids:
            self.set_status("资料已保存，未选择的批次留待以后发送。", "ok")
            return
        ident = self.project_id
        self.run("sent", lambda: self.store.send(ident, ids))

    def sync(self, ident=None):
        if self.busy:
            return
        if self.mode.get() == "none":
            self.set_status("仅导出模式不连接 Orca，资料保留在导出目录。", "muted")
            return
        ident = ident or self.project_id
        if not ident:
            self.set_status("保存到项目后会自动核对 Orca 接收状态。", "muted")
            return
        if not self.store.get(ident).get("binding"):
            self.set_status("资料已保存，尚未发送至 Orca。", "muted")
            return
        self.run("synced", lambda: self.store.reconcile(ident))

    def show_status(self, project):
        states = [b["delivery"] for b in project["batches"]]
        current = next((b for b in project["batches"] if b["id"] == self.batch_id), None)
        prefix = ("本批" + STATES[current["delivery"]] + "。项目状态：") if current else "项目历史状态："
        text = prefix + "  ·  ".join(f"{label} {states.count(key)} 批" for key, label in STATES.items() if states.count(key))
        if project.get("sync_warning"):
            text += "。" + project["sync_warning"]
            self.set_status(text, "warn")
        else:
            self.set_status(text, "ok")

    def poll(self):
        self._poll_after_id = None
        if not self.win.winfo_exists():
            return
        try:
            self.drain_events()
        except Exception as exc:
            self.busy = False
            self.activity.stop()
            self.activity.pack_forget()
            self.confirm.configure(state="normal")
            for control in self.controls:
                control.configure(state="normal")
            if hasattr(self.app, "archiving_jobs"):
                self.app.archiving_jobs.discard(self.job.get("jobdir"))
            self.set_status("界面更新失败，资料保留，可重新打开窗口：" + str(exc), "error")
        finally:
            try:
                if self.win.winfo_exists():
                    self._poll_after_id = self.win.after(80, self.poll)
            except tk.TclError:
                pass

    def drain_events(self):
        try:
            kind, result, error = self.events.get_nowait()
            self.busy = False
            self.activity.stop()
            self.activity.pack_forget()
            self.confirm.configure(state="normal")
            if kind in ("saved", "export_only", "packaged", "delivered"):
                self.app.archiving_jobs.discard(self.job.get("jobdir"))
            for control in self.controls:
                control.configure(state="normal")
            if hasattr(self, "recent_choice"):
                self.recent_choice.configure(state="readonly")
            if self.mode.get() == "none" and self.orca_visible:
                self.send_check.configure(state="disabled")
            if error:
                self.set_status(error + " 已导出的资料仍然保留。", "error")
                self.app.note("项目资料操作提示：" + error)
                if kind in ("sent", "synced"):
                    self.sync_button.pack(side="left", padx=(self.px(6), 0))
            elif kind in ("relocated_last", "relocated_other"):
                if kind == "relocated_last":
                    self.last = result
                    self.last_path.set(result["root"])
                else:
                    self.other.set(result["root"])
                self.recent = self.store.recent()
                if hasattr(self, "recent_choice"):
                    self.recent_choice.configure(values=[p["name"] + "  —  " + p["root"] for p in self.recent])
                self.app.service.resolve_archived_job(self.job)
                self.source = Path(self.job["result"]["folder"])
                self.changed()
                self.set_status("项目重新定位完成，历史资料已校验。", "ok")
            elif kind == "export_only":
                self.source = Path(result)
                self.canonical_target.set(result)
                if self.app.job and self.app.job.get("jobdir") == self.job.get("jobdir"):
                    self.app.job = self.job
                self.finish_delivery()
            elif kind == "saved":
                self.project_id, self.batch_id, path = result
                self.source = Path(path)
                self.canonical_target.set(path)
                self.recent = self.store.recent()
                if self.app.job and self.app.job.get("jobdir") == self.job.get("jobdir"):
                    self.app.job = self.job
                self.finish_delivery()
            elif kind == "delivered":
                self.package_path = result
                self.target.set(result)
                self.job["delivery_result"] = {
                    "path": result,
                    "ai": self.requested_options["ai"],
                    "zip": self.requested_options["zip"],
                }
                from .service import atomic_json

                try:
                    atomic_json(Path(self.job["jobdir"]) / "job.json", self.job)
                except OSError:
                    pass
                if self.app.job and self.app.job.get("jobdir") == self.job.get("jobdir"):
                    self.app.job = self.job
                label = ("AI 资料包" if self.requested_options["ai"] else "完整资料") + (
                    " ZIP" if self.requested_options["zip"] else "文件夹"
                )
                msg = label + "已保存并校验。" + ("项目原始批次和历史资料保持完整。" if self.project_id else "")
                level = "ok"
                try:
                    self.app.service.update_settings(
                        export_ai=self.requested_options["ai"],
                        export_zip=self.requested_options["zip"],
                        open_after_save=self.requested_options["open"],
                    )
                except Exception as exc:
                    msg += " 选项偏好未能保存：" + str(exc)
                    level = "warn"
                if self.requested_options["open"]:
                    try:
                        from .package import reveal_result

                        reveal_result(result)
                    except Exception as exc:
                        msg += " 自动打开失败，请点击预览资料：" + str(exc)
                        level = "warn"
                self.set_status(msg, level)
                self.after_project_delivery()
            elif kind in ("sent", "synced"):
                self.show_status(result)
                if any(n["status"] == "uncertain" for n in result["notifications"]) or self.polls >= 6:
                    self.sync_button.pack(side="left", padx=(self.px(6), 0))
                if (
                    self.project_id
                    and any(n["status"] in ("accepted", "uncertain") for n in result["notifications"])
                    and self.polls < 6
                ):
                    self.polls += 1
                    self._sync_after_id = self.win.after(
                        10000,
                        lambda: self.sync(self.project_id) if self.win.winfo_exists() and not self.busy else None,
                    )
        except queue.Empty:
            pass

    def _on_win_destroy(self, event):
        if event.widget is not self.win:
            return
        for attr in ("_poll_after_id", "_sync_after_id"):
            aid = getattr(self, attr, None)
            if aid is not None:
                try:
                    self.win.after_cancel(aid)
                except tk.TclError:
                    pass
                setattr(self, attr, None)

    def close(self):
        if self.busy:
            self.set_status("正在保存或等待回执，请稍候。资料会保留。", "warn")
        else:
            for attr in ("_poll_after_id", "_sync_after_id"):
                aid = getattr(self, attr, None)
                if aid is not None:
                    try:
                        self.win.after_cancel(aid)
                    except tk.TclError:
                        pass
                    setattr(self, attr, None)
            if hasattr(self.app, "_active_result_dialogs") and self in self.app._active_result_dialogs:
                self.app._active_result_dialogs.remove(self)
            self.win.destroy()


class PendingDialog:
    def __init__(self, parent, batches):
        self.parent = parent
        self.win = tk.Toplevel(parent.win)
        self.win.title("确认待发送资料")
        self.win.configure(bg=ui.PAPER)
        px = parent.px
        self.win.minsize(px(500), px(330))
        self.win.transient(parent.win)
        self.win.grab_set()

        # Pack fixed action bar FIRST at bottom so buttons can NEVER be clipped out
        footer = tk.Frame(self.win, bg=ui.PAPER)
        footer.pack(side="bottom", fill="x")
        tk.Frame(footer, bg=ui.LINE, height=1).pack(fill="x")
        actions = tk.Frame(footer, bg=ui.PAPER)
        actions.pack(fill="x", padx=px(22), pady=px(14))
        ttk.Button(actions, text="只保存，暂不发送", style="Plain.TButton", command=self.close, cursor="hand2").pack(
            side="left"
        )
        self.send_btn = ttk.Button(
            actions, text="确认发送所选批次", style="Primary.TButton", command=self.send, cursor="hand2"
        )
        self.send_btn.pack(side="right")

        frame = tk.Frame(self.win, bg=ui.PAPER)
        frame.pack(fill="both", expand=True, padx=px(22), pady=(px(18), px(10)))
        parent.label(frame, "选择要一起发送的资料批次", 17, True).pack(anchor="w")
        parent.label(
            frame,
            "默认包含所有尚未发送的批次。取消勾选的资料会保留在本地，留待以后发送。",
            12,
            color=ui.MUTED,
            wraplength=px(540),
        ).pack(anchor="w", pady=(px(6), px(10)))

        scroll = ui.ScrollBody(frame, ui.SURFACE)
        scroll.configure(highlightthickness=1, highlightbackground=ui.LINE)
        scroll.pack(fill="both", expand=True)
        rows = scroll.body
        self.choices = []
        for batch in batches:
            value = tk.BooleanVar(value=True)
            self.choices.append((batch["id"], value))
            kind = batch["source_kind"]
            source = (
                "普通消息"
                if "ordinary" in kind
                else "合并聊天记录"
                if "merged" in kind or kind == "hover_native_copy"
                else "手动复制记录"
                if "clipboard" in kind
                else "既有导出"
            )
            title = f"  {batch['name']}  ·  {source}  ·  {datetime.fromtimestamp(batch['saved_at']).strftime('%m-%d %H:%M')}"
            ttk.Checkbutton(
                rows,
                text=title,
                variable=value,
                style="ModernSurface.TCheckbutton",
                command=self._sync_send_label,
                cursor="hand2",
            ).pack(anchor="w", padx=px(12), pady=px(5))
        self._sync_send_label()
        self.win.bind("<Escape>", lambda _e: self.close())
        self.win.protocol("WM_DELETE_WINDOW", self.close)
        ui.center_window(self.win, parent.win, px(600), px(400))

    def _sync_send_label(self):
        count = sum(1 for _, v in self.choices if v.get())
        if count:
            self.send_btn.configure(text=f"确认发送所选 ({count} 批)", state="normal")
        else:
            self.send_btn.configure(text="请至少勾选 1 批", state="disabled")

    def _on_win_destroy(self, event):
        if event.widget is not self.win:
            return
        for attr in ("_poll_after_id", "_sync_after_id"):
            aid = getattr(self, attr, None)
            if aid is not None:
                try:
                    self.win.after_cancel(aid)
                except tk.TclError:
                    pass
                setattr(self, attr, None)

    def close(self):
        self.win.grab_release()
        self.win.destroy()
        self.parent.set_status("资料已保存，未选批次继续保留。", "ok")

    def send(self):
        ids = [ident for ident, value in self.choices if value.get()]
        self.win.grab_release()
        self.win.destroy()
        self.parent.send_selected(ids)


class SettingsDialog:
    """Optional extension settings (e.g. Orca bot integration)."""

    def __init__(self, app):
        self.app = app
        self.win = tk.Toplevel(app.root)
        self.win.title("扩展设置")
        self.win.configure(bg=ui.PAPER)
        scale = min(app.root.winfo_fpixels("1i") / 96, 1.4)
        px = lambda n: round(n * scale)
        self.win.minsize(px(450), px(250))
        self.win.transient(app.root)
        self.win.grab_set()

        footer = tk.Frame(self.win, bg=ui.PAPER)
        footer.pack(side="bottom", fill="x")
        tk.Frame(footer, bg=ui.LINE, height=1).pack(fill="x")
        actions = tk.Frame(footer, bg=ui.PAPER)
        actions.pack(fill="x", padx=px(20), pady=px(12))
        ttk.Button(actions, text="取消", style="Plain.TButton", command=self.close, cursor="hand2").pack(side="left")
        ttk.Button(actions, text="保存设置", style="Primary.TButton", command=self.save, cursor="hand2").pack(side="right")

        body = tk.Frame(self.win, bg=ui.PAPER)
        body.pack(fill="both", expand=True, padx=px(20), pady=px(16))
        tk.Label(body, text="可选扩展：Orca 协作联动", bg=ui.PAPER, fg=ui.INK, font=(ui.FONT, -px(15), "bold")).pack(
            anchor="w"
        )
        tk.Label(
            body,
            text="默认关闭。开启后，保存结果窗口将显示“同时发送至 Orca”选项，需本机已安装 Orca CLI。",
            bg=ui.PAPER,
            fg=ui.MUTED,
            font=(ui.FONT, -px(12)),
            wraplength=px(450),
            justify="left",
        ).pack(anchor="w", pady=(px(4), px(12)))

        self.enabled = tk.BooleanVar(value=bool(app.service.settings.get("orca_enabled", False)))
        self.bot_name = tk.StringVar(value=app.service.settings.get("orca_bot_name", ""))
        ttk.Checkbutton(
            body,
            text="  在保存窗口启用 Orca 项目发送联动",
            variable=self.enabled,
            style="ModernPaper.TCheckbutton",
            command=self._sync_entry,
            cursor="hand2",
        ).pack(anchor="w")
        row = tk.Frame(body, bg=ui.PAPER)
        row.pack(fill="x", pady=(px(10), 0))
        tk.Label(row, text="目标 Bot 名称", bg=ui.PAPER, fg=ui.MUTED, font=(ui.FONT, -px(12))).pack(
            side="left", padx=(0, px(10))
        )
        self.bot_entry = ttk.Entry(row, textvariable=self.bot_name, style="Modern.TEntry")
        self.bot_entry.pack(side="left", fill="x", expand=True)
        self._sync_entry()
        self.win.bind("<Escape>", lambda _e: self.close())
        self.win.protocol("WM_DELETE_WINDOW", self.close)
        ui.center_window(self.win, app.root, px(510), px(285))

    def _sync_entry(self):
        self.bot_entry.configure(state="normal" if self.enabled.get() else "disabled")

    def save(self):
        self.app.service.settings["orca_enabled"] = bool(self.enabled.get())
        self.app.service.settings["orca_bot_name"] = self.bot_name.get().strip()
        self.app.service.save_settings()
        self.app.note("扩展设置已保存。")
        self.close()

    def _on_win_destroy(self, event):
        if event.widget is not self.win:
            return
        for attr in ("_poll_after_id", "_sync_after_id"):
            aid = getattr(self, attr, None)
            if aid is not None:
                try:
                    self.win.after_cancel(aid)
                except tk.TclError:
                    pass
                setattr(self, attr, None)

    def close(self):
        self.win.grab_release()
        self.win.destroy()


def show(app, job=None):
    if app.busy:
        app.note("请等待当前导出或补全完成，再保存这批资料。")
        return None
    job = job or app.job
    if not job or not job.get("result"):
        app.note("当前没有可保存的导出资料。")
        return None
    return ResultDialog(app, job)
