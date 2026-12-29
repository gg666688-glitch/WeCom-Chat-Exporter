"""In-app WeCom account picker and switcher dialog matching WeCom Desk design tokens."""
from __future__ import annotations

from pathlib import Path
import queue
import threading
import tkinter as tk
from tkinter import ttk

from . import ui
from .accounts import AccountResolution, DiscoveredAccount, brief_path_label
from .native_dialogs import ask_directory


class AccountPickerDialog:
    """Friendly in-app WeCom account selection and switching dialog."""

    def __init__(self, app, *, initial_resolution: AccountResolution | None = None, on_bound=None):
        self.app = app
        self.service = app.service
        self.on_bound = on_bound
        self.resolution = initial_resolution
        self.selected_path: str = ""
        self.bound_account: DiscoveredAccount | None = None
        self._cards: dict[str, dict[str, tk.Widget]] = {}
        self._scan_token = 0
        self._scan_queue: queue.Queue = queue.Queue()
        self._poll_after_id = None

        self.win = tk.Toplevel(app.root)
        is_switch = bool(
            (self.resolution and self.resolution.state == "bound")
            or (self.resolution is None and self.service.get_setting("ordinary_account"))
        )
        self.win.title("切换企微账号" if is_switch else "选择企微账号")
        self.win.configure(bg=ui.PAPER)
        scale = ui.ui_scale(app.root)
        self.px = lambda n: round(n * scale)
        self.win.transient(app.root)
        self.win.grab_set()
        self.win.minsize(self.px(560), self.px(440))

        self._build_layout()
        if self.resolution is not None:
            self._render_state()
        else:
            self._rescan()

        self.win.bind("<Escape>", lambda _e: self.close())
        self.win.protocol("WM_DELETE_WINDOW", self.close)
        self.win.bind("<Destroy>", self._on_win_destroy, add="+")
        self.win.update_idletasks()
        desired_h = min(max(self.px(490), self.win.winfo_reqheight() + self.px(24)), self.win.winfo_screenheight() - 90)
        ui.center_window(self.win, app.root, self.px(650), desired_h)

    def _build_layout(self):
        px = self.px

        # 1. Header
        head_wrap = tk.Frame(self.win, bg=ui.PAPER)
        head_wrap.pack(fill="x")
        head = tk.Frame(head_wrap, bg=ui.SKY)
        head.pack(fill="x")
        tk.Frame(head_wrap, bg=ui.SKY_BORDER, height=1).pack(fill="x")

        title_row = tk.Frame(head, bg=ui.SKY)
        title_row.pack(fill="x", padx=px(20), pady=(px(14), px(2)))
        self.title_lbl = tk.Label(
            title_row,
            text="选择企微账号",
            bg=ui.SKY,
            fg=ui.INK,
            font=(ui.FONT, -px(17), "bold"),
            anchor="w",
        )
        self.title_lbl.pack(side="left")

        self.count_badge_box, self.count_badge_lbl = ui.pill_badge(
            title_row, "", fg=ui.BLUE, bg=ui.PAPER, px=px, bold=True
        )
        self.count_badge_box.pack(side="left", padx=(px(10), 0))

        self.subtitle_lbl = tk.Label(
            head,
            text="",
            bg=ui.SKY,
            fg=ui.SUB_INK,
            font=(ui.FONT, -px(12)),
            wraplength=px(590),
            justify="left",
            anchor="w",
        )
        self.subtitle_lbl.pack(fill="x", padx=px(20), pady=(px(2), px(12)))

        # 2. Inline Feedback Banner (hidden when empty)
        self.banner_wrap = tk.Frame(self.win, bg=ui.PAPER)
        self.banner_box = tk.Frame(self.banner_wrap, bg=ui.WARN_BG, highlightthickness=1, highlightbackground="#f5d08a")
        self.banner_box.pack(fill="x", padx=px(20), pady=(px(10), 0))
        self.banner_lbl = tk.Label(
            self.banner_box,
            text="",
            bg=ui.WARN_BG,
            fg=ui.WARN,
            font=(ui.FONT, -px(12)),
            wraplength=px(570),
            justify="left",
            anchor="w",
            padx=px(12),
            pady=px(8),
        )
        self.banner_lbl.pack(fill="x")

        # 3. Fixed Footer
        footer_wrap = tk.Frame(self.win, bg=ui.PAPER)
        footer_wrap.pack(side="bottom", fill="x")
        tk.Frame(footer_wrap, bg=ui.LINE, height=1).pack(fill="x")

        # Manual fallback hint bar
        hint_bar = tk.Frame(footer_wrap, bg=ui.SURFACE)
        hint_bar.pack(fill="x")
        tk.Label(
            hint_bar,
            text="未找到目标账号？可手动选择包含 CacheMapping 的账号目录（通常位于 文档\\WXWork\\<数字编号>）。",
            bg=ui.SURFACE,
            fg=ui.MUTED,
            font=(ui.FONT, -px(11)),
            wraplength=px(600),
            justify="left",
            anchor="w",
        ).pack(fill="x", padx=px(20), pady=(px(7), px(7)))
        tk.Frame(footer_wrap, bg=ui.LINE, height=1).pack(fill="x")

        actions = tk.Frame(footer_wrap, bg=ui.PAPER)
        actions.pack(fill="x", padx=px(20), pady=px(12))

        ttk.Button(
            actions,
            text="手动选择账号目录…",
            style="Plain.TButton",
            command=self._choose_manual_dir,
            cursor="hand2",
        ).pack(side="left")
        self.rescan_btn = ttk.Button(
            actions,
            text="重新扫描",
            style="Link.TButton",
            command=self._rescan,
            cursor="hand2",
        )
        self.rescan_btn.pack(side="left", padx=(px(6), 0))
        ttk.Button(
            actions,
            text="更换扫描根目录…",
            style="Link.TButton",
            command=self._change_cache_root,
            cursor="hand2",
        ).pack(side="left", padx=(px(2), 0))

        self.confirm_btn = ttk.Button(
            actions,
            text="确认绑定",
            style="Primary.TButton",
            command=self._confirm_selected,
            cursor="hand2",
        )
        self.confirm_btn.pack(side="right")
        ttk.Button(
            actions,
            text="取消",
            style="Plain.TButton",
            command=self.close,
            cursor="hand2",
        ).pack(side="right", padx=(0, px(8)))

        # 4. Scrollable Account List Body
        self.scroll = ui.ScrollBody(self.win, bg=ui.PAPER)
        self.scroll.pack(fill="both", expand=True, padx=px(16), pady=(px(10), px(8)))

    def _show_banner(self, text: str, level: str = "warn"):
        if not text:
            self.banner_wrap.pack_forget()
            return
        palette = {
            "warn": (ui.WARN, ui.WARN_BG, "#f5d08a"),
            "error": (ui.ERROR, ui.ERROR_BG, "#f3b8c6"),
            "info": (ui.BLUE, ui.INFO_BG, ui.SKY_BORDER),
            "ok": (ui.SUCCESS, ui.SUCCESS_BG, "#b9e6d5"),
        }
        fg, bg, border = palette.get(level, palette["warn"])
        self.banner_box.configure(bg=bg, highlightbackground=border)
        self.banner_lbl.configure(text=text, fg=fg, bg=bg)
        self.banner_wrap.pack(fill="x", before=self.scroll)

    def _clear_list(self):
        for child in self.scroll.body.winfo_children():
            child.destroy()
        self._cards.clear()

    def _render_state(self):
        px = self.px
        res = self.resolution
        report = res.report
        usable = report.usable_accounts
        is_switch = res.state == "bound"

        self.title_lbl.configure(text="切换企微账号" if is_switch else "选择企微账号")
        self.confirm_btn.configure(text="切换为此账号" if is_switch else "确认绑定")

        if usable:
            self.count_badge_lbl.configure(text=f"发现 {len(usable)} 个可用账号", fg=ui.BLUE, bg=ui.PAPER)
            self.count_badge_box.configure(bg=ui.PAPER)
        else:
            self.count_badge_lbl.configure(text="未发现可用账号", fg=ui.WARN, bg=ui.WARN_BG)
            self.count_badge_box.configure(bg=ui.WARN_BG)

        if res.state == "bound" and res.account is not None:
            self.subtitle_lbl.configure(
                text=f"当前已绑定「{res.account.display_title}」。选择下方其他账号即可无缝切换，不会影响已有导出任务。"
            )
            self._show_banner("")
        elif res.state == "invalid_bound":
            self.subtitle_lbl.configure(
                text="请选择一个有效的企微账号完成重新绑定，之后将自动记住。"
            )
            self._show_banner(res.message, level="error")
        elif res.state == "multiple":
            self.subtitle_lbl.configure(
                text="已按最近缓存活跃时间排序。请选择您正在导出的企微账号，绑定后下次会自动记住。"
            )
            self._show_banner("")
        elif res.state == "needs_confirm":
            self.subtitle_lbl.configure(
                text="发现 1 个待确认账号。请核对目录与活跃时间后点击确认绑定。"
            )
            self._show_banner(res.message, level="warn")
        elif res.state == "auto_bound" and res.account is not None:
            self.subtitle_lbl.configure(
                text=f"已自动识别唯一账号「{res.account.display_title}」。您可以直接确认使用，或手动更换其他目录。"
            )
            self._show_banner("")
        else:
            self.subtitle_lbl.configure(
                text="未能自动定位可用的企微账号目录。请确认企业微信已登录，或使用下方手动入口选择目录。"
            )
            self._show_banner(res.message, level="warn")

        self._clear_list()

        # Default selection: currently bound -> first usable account
        if self.selected_path and not any(str(a.path) == self.selected_path for a in usable):
            self.selected_path = ""
        if not self.selected_path and usable:
            bound = next((a for a in usable if a.is_bound), None)
            self.selected_path = str((bound or usable[0]).path)

        if not usable:
            self._render_empty_state(report.error or res.message)
        else:
            for item in usable:
                self._render_account_card(item)

        if report.incomplete_accounts:
            note_box = tk.Frame(self.scroll.body, bg=ui.SURFACE, highlightthickness=1, highlightbackground=ui.LINE)
            note_box.pack(fill="x", padx=px(4), pady=(px(8), px(4)))
            tk.Label(
                note_box,
                text=(
                    f"已自动跳过 {len(report.incomplete_accounts)} 个不完整或无权限的企微目录"
                    "（缺少有效的 CacheMapping 缓存索引），以免误选导致导出失败。"
                ),
                bg=ui.SURFACE,
                fg=ui.MUTED,
                font=(ui.FONT, -px(11)),
                wraplength=px(560),
                justify="left",
                anchor="w",
                padx=px(12),
                pady=px(8),
            ).pack(fill="x")

        self._sync_selection_visuals()

    def _render_empty_state(self, reason: str):
        px = self.px
        card = tk.Frame(self.scroll.body, bg=ui.SURFACE, highlightthickness=1, highlightbackground=ui.LINE)
        card.pack(fill="x", padx=px(4), pady=px(8))
        inner = tk.Frame(card, bg=ui.SURFACE)
        inner.pack(fill="x", padx=px(18), pady=px(18))
        tk.Label(
            inner,
            text="未自动发现可用的企微账号",
            bg=ui.SURFACE,
            fg=ui.INK,
            font=(ui.FONT, -px(14), "bold"),
            anchor="w",
        ).pack(fill="x")
        tk.Label(
            inner,
            text=reason,
            bg=ui.SURFACE,
            fg=ui.SUB_INK,
            font=(ui.FONT, -px(12)),
            wraplength=px(540),
            justify="left",
            anchor="w",
        ).pack(fill="x", pady=(px(6), px(10)))
        tk.Label(
            inner,
            text=(
                "排查建议：\n"
                "1. 如果您的企业微信数据存放在自定义位置（例如 D 盘），请点击下方“更换扫描根目录…”选择 WXWork 文件夹。\n"
                "2. 您也可以直接点击“手动选择账号目录…”，选中包含 CacheMapping 子目录的账号文件夹。"
            ),
            bg=ui.SURFACE,
            fg=ui.MUTED,
            font=(ui.FONT, -px(11)),
            wraplength=px(540),
            justify="left",
            anchor="w",
        ).pack(fill="x")

    def _render_account_card(self, item: DiscoveredAccount):
        px = self.px
        path_str = str(item.path)

        card = tk.Frame(
            self.scroll.body,
            bg=ui.PAPER,
            highlightthickness=1,
            highlightbackground=ui.LINE,
            cursor="hand2",
        )
        card.pack(fill="x", padx=px(4), pady=(0, px(8)))

        inner = tk.Frame(card, bg=ui.PAPER)
        inner.pack(fill="x", padx=px(14), pady=px(11))

        top = tk.Frame(inner, bg=ui.PAPER)
        top.pack(fill="x")

        radio_lbl = tk.Label(
            top,
            text="○",
            bg=ui.PAPER,
            fg=ui.MUTED,
            font=(ui.FONT, -px(14), "bold"),
            width=2,
            anchor="w",
        )
        radio_lbl.pack(side="left")

        title_lbl = tk.Label(
            top,
            text=item.display_title,
            bg=ui.PAPER,
            fg=ui.INK,
            font=(ui.FONT, -px(14), "bold"),
            anchor="w",
        )
        title_lbl.pack(side="left")

        # Status & context badges
        badges_frame = tk.Frame(top, bg=ui.PAPER)
        badges_frame.pack(side="left", padx=(px(8), 0))
        if item.is_bound:
            b, _ = ui.pill_badge(badges_frame, "✓ 当前绑定", fg=ui.SUCCESS, bg=ui.SUCCESS_BG, px=px, bold=True)
            b.pack(side="left", padx=(0, px(5)))
        if item.is_last_used and not item.is_bound:
            b, _ = ui.pill_badge(badges_frame, "上次使用", fg=ui.BLUE, bg=ui.INFO_BG, px=px, bold=True)
            b.pack(side="left", padx=(0, px(5)))
        elif item.is_last_used:
            b, _ = ui.pill_badge(badges_frame, "上次使用", fg=ui.BLUE, bg=ui.INFO_BG, px=px)
            b.pack(side="left", padx=(0, px(5)))
        if item.status == "needs_confirm":
            b, _ = ui.pill_badge(badges_frame, "待确认", fg=ui.WARN, bg=ui.WARN_BG, px=px, bold=True)
            b.pack(side="left", padx=(0, px(5)))
        elif not item.identity_confirmed:
            b, _ = ui.pill_badge(badges_frame, "未备注名称", fg=ui.MUTED, bg=ui.CANVAS, px=px)
            b.pack(side="left", padx=(0, px(5)))

        rename_lbl = tk.Label(
            top,
            text="备注名称",
            bg=ui.PAPER,
            fg=ui.BLUE,
            font=(ui.FONT, -px(11)),
            padx=px(6),
            pady=px(2),
            cursor="hand2",
        )
        rename_lbl.pack(side="right")
        rename_lbl.bind("<Button-1>", lambda _e, p=item.path, cur=item.alias: self._rename_account(p, cur))

        meta_lbl = tk.Label(
            inner,
            text="  ·  ".join(item.subtitle_parts),
            bg=ui.PAPER,
            fg=ui.SUB_INK,
            font=(ui.FONT, -px(11)),
            anchor="w",
            justify="left",
        )
        meta_lbl.pack(fill="x", padx=(px(24), 0), pady=(px(4), 0))

        act_lbl = tk.Label(
            inner,
            text=item.activity_summary,
            bg=ui.PAPER,
            fg=ui.WARN if item.status == "needs_confirm" else ui.MUTED,
            font=(ui.FONT, -px(11)),
            anchor="w",
            justify="left",
            wraplength=px(540),
        )
        act_lbl.pack(fill="x", padx=(px(24), 0), pady=(px(2), 0))

        def on_select(_event=None, target=path_str):
            self.selected_path = target
            self._sync_selection_visuals()

        def on_double_click(_event=None, target=path_str):
            self.selected_path = target
            self._sync_selection_visuals()
            self._confirm_selected()

        clickable = [card, inner, top, radio_lbl, title_lbl, badges_frame, meta_lbl, act_lbl]
        for widget in clickable:
            widget.bind("<Button-1>", on_select)
            widget.bind("<Double-Button-1>", on_double_click)

        self._cards[path_str] = {
            "card": card,
            "inner": inner,
            "top": top,
            "radio": radio_lbl,
            "title": title_lbl,
            "badges": badges_frame,
            "rename": rename_lbl,
            "meta": meta_lbl,
            "act": act_lbl,
        }

    def _sync_selection_visuals(self):
        for path_str, parts in self._cards.items():
            selected = path_str == self.selected_path
            bg = ui.INFO_BG if selected else ui.PAPER
            border = ui.BLUE if selected else ui.LINE
            parts["card"].configure(bg=bg, highlightbackground=border, highlightthickness=2 if selected else 1)
            for key in ("inner", "top", "radio", "title", "badges", "rename", "meta", "act"):
                parts[key].configure(bg=bg)
            parts["radio"].configure(text="●" if selected else "○", fg=ui.BLUE if selected else ui.MUTED)
        self.confirm_btn.configure(state="normal" if self.selected_path and self.selected_path in self._cards else "disabled")

    def _rename_account(self, account_path: Path, current_alias: str):
        px = self.px
        dlg = tk.Toplevel(self.win)
        dlg.title("设置账号备注名称")
        dlg.configure(bg=ui.PAPER)
        dlg.transient(self.win)
        dlg.grab_set()

        body = tk.Frame(dlg, bg=ui.PAPER)
        body.pack(fill="both", expand=True, padx=px(20), pady=px(16))
        tk.Label(
            body,
            text="为该企微账号设置易记名称（仅保存在本机设置中）",
            bg=ui.PAPER,
            fg=ui.INK,
            font=(ui.FONT, -px(13), "bold"),
            anchor="w",
        ).pack(fill="x")
        tk.Label(
            body,
            text=f"对应目录：{brief_path_label(account_path)}（留空则恢复默认显示）",
            bg=ui.PAPER,
            fg=ui.MUTED,
            font=(ui.FONT, -px(11)),
            anchor="w",
        ).pack(fill="x", pady=(px(4), px(10)))

        var = tk.StringVar(value=current_alias)
        entry = ttk.Entry(body, textvariable=var, style="Modern.TEntry")
        entry.pack(fill="x")
        entry.focus_set()
        entry.select_range(0, "end")

        btns = tk.Frame(body, bg=ui.PAPER)
        btns.pack(fill="x", pady=(px(14), 0))

        def _restore_parent_grab():
            if self.win.winfo_exists():
                try:
                    self.win.grab_set()
                except tk.TclError:
                    pass

        def save(_event=None):
            self.service.set_account_alias(account_path, var.get())
            dlg.grab_release()
            dlg.destroy()
            _restore_parent_grab()
            self._rescan(keep_selection=str(account_path))

        def cancel(_event=None):
            dlg.grab_release()
            dlg.destroy()
            _restore_parent_grab()

        ttk.Button(btns, text="保存备注", style="Primary.TButton", command=save, cursor="hand2").pack(side="right")
        ttk.Button(btns, text="取消", style="Plain.TButton", command=cancel, cursor="hand2").pack(
            side="right", padx=(0, px(8))
        )
        dlg.bind("<Return>", save)
        dlg.bind("<Escape>", cancel)
        dlg.protocol("WM_DELETE_WINDOW", cancel)
        ui.center_window(dlg, self.win, px(430), px(170))

    def _rescan(self, *, keep_selection: str = "", info_banner: str = ""):
        if keep_selection:
            self.selected_path = keep_selection
        self._scan_token += 1
        token = self._scan_token
        self.rescan_btn.configure(state="disabled")
        if self.resolution is None:
            self.count_badge_lbl.configure(text="正在扫描…", fg=ui.BLUE, bg=ui.PAPER)
            self.subtitle_lbl.configure(text="正在后台扫描本机企微账号目录，请稍候…")
            self.confirm_btn.configure(state="disabled")
        else:
            self._show_banner("正在后台重新扫描企微账号…", level="info")

        def worker():
            try:
                res = self.service.resolve_ordinary_account(auto_bind=False)
                err = ""
            except Exception:
                res = None
                err = "扫描企微账号时遇到异常，请重试或手动选择账号目录。"
            self._scan_queue.put((token, res, err, info_banner))

        threading.Thread(target=worker, daemon=True).start()
        self._schedule_scan_poll()

    def _schedule_scan_poll(self):
        if self._poll_after_id is not None or not self.win.winfo_exists():
            return
        self._poll_after_id = self.win.after(40, self._poll_scan_queue)

    def _poll_scan_queue(self):
        self._poll_after_id = None
        if not self.win.winfo_exists():
            return
        latest = None
        while True:
            try:
                latest = self._scan_queue.get_nowait()
            except queue.Empty:
                break
        if latest is not None:
            token, res, err, info_banner = latest
            if token == self._scan_token:
                self.rescan_btn.configure(state="normal")
                if res is not None:
                    self.resolution = res
                    self.app.account_resolution = res
                    self.app._sync_ordinary_badge()
                    self._render_state()
                    if info_banner:
                        self._show_banner(info_banner, level="info")
                elif err:
                    self._show_banner(err, level="error")
                return
        if self.win.winfo_exists():
            self._poll_after_id = self.win.after(40, self._poll_scan_queue)

    def _change_cache_root(self):
        try:
            chosen = ask_directory(self.win, "选择企业微信 WXWork 根目录", self.service.get_setting("cache_root"))
        except Exception as exc:
            self._show_banner(f"无法打开文件夹选择器：{exc}", level="error")
            return
        if not chosen:
            return
        self.service.update_settings(cache_root=chosen)
        self._rescan(info_banner="已更新扫描根目录并重新识别企微账号。")

    def _choose_manual_dir(self):
        try:
            chosen = ask_directory(
                self.win,
                "手动选择企微账号目录（目录内须包含 CacheMapping）",
                self.service.get_setting("cache_root"),
            )
        except Exception as exc:
            self._show_banner(f"无法打开文件夹选择器：{exc}", level="error")
            return
        if not chosen:
            return
        self._bind_and_finish(Path(chosen), source="manual")

    def _confirm_selected(self):
        if not self.selected_path:
            return
        self._bind_and_finish(Path(self.selected_path), source="selected")

    def _bind_and_finish(self, path: Path, *, source: str):
        try:
            bound = self.service.bind_ordinary_account(path, source=source)
        except ValueError as exc:
            self._show_banner(str(exc), level="error")
            return
        except Exception as exc:
            self._show_banner(f"绑定账号失败：{exc}", level="error")
            return
        self.bound_account = bound
        self.close()
        if self.on_bound is not None:
            self.on_bound(bound)

    def _on_win_destroy(self, event):
        if event.widget is not self.win:
            return
        if self._poll_after_id is not None:
            try:
                self.win.after_cancel(self._poll_after_id)
            except tk.TclError:
                pass
            self._poll_after_id = None

    def close(self):
        if self._poll_after_id is not None:
            try:
                self.win.after_cancel(self._poll_after_id)
            except tk.TclError:
                pass
            self._poll_after_id = None
        if self.win.winfo_exists():
            try:
                self.win.grab_release()
            except tk.TclError:
                pass
            self.win.destroy()


def open_account_picker(app, *, initial_resolution: AccountResolution | None = None, on_bound=None) -> AccountPickerDialog:
    return AccountPickerDialog(app, initial_resolution=initial_resolution, on_bound=on_bound)
