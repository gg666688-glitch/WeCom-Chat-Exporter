"""Unified Windows desktop design system, modern widgets, main window, log viewer and shortcut guide."""
from __future__ import annotations

import os
import tkinter as tk
from tkinter import ttk

import win32clipboard as clipboard
from PIL import Image, ImageDraw, ImageTk

from . import APP_BUILD, APP_NAME, APP_SUBTITLE, APP_VERSION
from .paths import resource_path


# Design Tokens (Modern Windows 11 Light Palette)
PAPER = "#ffffff"
CANVAS = "#f3f6fb"
SURFACE = "#f8fafd"
SKY = "#ebf2ff"
SKY_BORDER = "#d4e2fc"
INK = "#14213d"
SUB_INK = "#394a66"
MUTED = "#60728a"
BLUE = "#2557d6"
BLUE_HOVER = "#1d47b8"
BLUE_PRESS = "#163896"
LINE = "#dde5f0"
SUCCESS = "#0e7a56"
SUCCESS_BG = "#e8f7f1"
WARN = "#b45309"
WARN_BG = "#fef6e7"
ERROR = "#be123c"
ERROR_BG = "#fef1f4"
INFO_BG = "#eef4ff"
FONT = "Microsoft YaHei UI"


def ui_scale(root: tk.Misc, cap: float = 1.4) -> float:
    """Unified DPI scale factor capped for balanced desktop layout."""
    try:
        return min(root.winfo_fpixels("1i") / 96, cap)
    except tk.TclError:
        return 1.0


def monitor_work_area(widget: tk.Misc) -> tuple[int, int, int, int]:
    """Return (left, top, right, bottom) work area of the monitor containing widget."""
    try:
        import ctypes
        from ctypes import wintypes

        class _MONITORINFO(ctypes.Structure):
            _fields_ = [
                ("cbSize", wintypes.DWORD),
                ("rcMonitor", wintypes.RECT),
                ("rcWork", wintypes.RECT),
                ("dwFlags", wintypes.DWORD),
            ]

        hwnd = widget.winfo_id()
        user32 = ctypes.windll.user32
        hmon = user32.MonitorFromWindow(hwnd, 2)  # MONITOR_DEFAULTTONEAREST
        if hmon:
            info = _MONITORINFO()
            info.cbSize = ctypes.sizeof(_MONITORINFO)
            if user32.GetMonitorInfoW(hmon, ctypes.byref(info)):
                r = info.rcWork
                if r.right > r.left and r.bottom > r.top:
                    return r.left, r.top, r.right, r.bottom
    except Exception:
        pass
    return 0, 0, widget.winfo_screenwidth(), widget.winfo_screenheight()


def center_window(win: tk.Toplevel | tk.Tk, parent: tk.Misc | None = None, width: int | None = None, height: int | None = None):
    """Center a window on its parent or the monitor work area, supporting multi-monitor setups."""
    win.update_idletasks()
    w = width or win.winfo_width() or win.winfo_reqwidth()
    h = height or win.winfo_height() or win.winfo_reqheight()
    ref = parent if (parent is not None and parent.winfo_exists()) else win
    ml, mt, mr, mb = monitor_work_area(ref)
    mw, mh = mr - ml, mb - mt
    w = min(w, max(200, mw - 40))
    h = min(h, max(160, mh - 60))
    if parent is not None and parent.winfo_exists() and parent.winfo_viewable():
        px = parent.winfo_rootx() + (parent.winfo_width() - w) // 2
        py = parent.winfo_rooty() + (parent.winfo_height() - h) // 2
    else:
        px = ml + (mw - w) // 2
        py = mt + (mh - h) // 2
    px = max(ml + 12, min(px, mr - w - 12))
    py = max(mt + 12, min(py, mb - h - 12))
    win.geometry(f"{w}x{h}+{px}+{py}")


def pill_badge(parent, text: str, fg: str = SUB_INK, bg: str = INFO_BG, px=lambda n: n, bold: bool = False):
    """Compact semantic pill label that never relies on color alone."""
    holder = tk.Frame(parent, bg=bg)
    lbl = tk.Label(
        holder,
        text=text,
        bg=bg,
        fg=fg,
        font=(FONT, -px(11), "bold" if bold else "normal"),
        padx=px(8),
        pady=px(2),
        bd=0,
    )
    lbl.pack()
    return holder, lbl


def _draw_checkbox(size: int, checked: bool, disabled: bool, bg: str) -> Image.Image:
    s = size * 3
    img = Image.new("RGB", (s, s), bg)
    draw = ImageDraw.Draw(img)
    pad = 3
    r = max(6, round(s * 0.22))
    if checked:
        fill = "#b8c7e8" if disabled else BLUE
        draw.rounded_rectangle((pad, pad, s - pad - 1, s - pad - 1), r, fill=fill, outline=fill, width=3)
        # Crisp white checkmark
        pts = [(s * 0.26, s * 0.52), (s * 0.43, s * 0.70), (s * 0.76, s * 0.32)]
        draw.line(pts, fill=PAPER, width=max(4, round(s * 0.11)), joint="curve")
    else:
        fill = "#f3f5f9" if disabled else PAPER
        outline = "#cfd8e6" if disabled else "#9cb0cc"
        draw.rounded_rectangle((pad, pad, s - pad - 1, s - pad - 1), r, fill=fill, outline=outline, width=max(3, round(s * 0.08)))
    return img.resize((size, size), Image.Resampling.LANCZOS)


def _draw_radio(size: int, selected: bool, disabled: bool, bg: str) -> Image.Image:
    s = size * 3
    img = Image.new("RGB", (s, s), bg)
    draw = ImageDraw.Draw(img)
    pad = 3
    if selected:
        fill = "#b8c7e8" if disabled else BLUE
        draw.ellipse((pad, pad, s - pad - 1, s - pad - 1), fill=fill, outline=fill)
        inner = round(s * 0.29)
        draw.ellipse((inner, inner, s - inner - 1, s - inner - 1), fill=PAPER)
    else:
        fill = "#f3f5f9" if disabled else PAPER
        outline = "#cfd8e6" if disabled else "#9cb0cc"
        draw.ellipse((pad, pad, s - pad - 1, s - pad - 1), fill=fill, outline=outline, width=max(3, round(s * 0.08)))
    return img.resize((size, size), Image.Resampling.LANCZOS)


def _button_styles(root, px):
    style = ttk.Style(root)
    style.theme_use("clam")
    style.configure(
        "Slim.Horizontal.TProgressbar",
        troughcolor=LINE,
        background=BLUE,
        bordercolor=LINE,
        lightcolor=BLUE,
        darkcolor=BLUE,
    )
    style.configure(
        "Modern.Vertical.TScrollbar",
        background="#cbd6e6",
        troughcolor=PAPER,
        bordercolor=PAPER,
        arrowcolor=MUTED,
        gripcount=0,
    )
    if not hasattr(root, "ui_images"):
        root.ui_images = []

    def shape(fill, border, bg=PAPER):
        size = max(20, px(24))
        sheet = Image.new("RGB", (size * 3, size * 3), bg)
        ImageDraw.Draw(sheet).rounded_rectangle(
            (1, 1, size * 3 - 2, size * 3 - 2),
            max(4, px(7)) * 3,
            fill,
            border,
            max(1, px(1)) * 3,
        )
        frame = ImageTk.PhotoImage(sheet.resize((size, size), Image.Resampling.LANCZOS))
        root.ui_images.append(frame)
        return frame

    for name, face, edge, over, down, color, pad, bg in (
        ("Primary", BLUE, BLUE, BLUE_HOVER, BLUE_PRESS, PAPER, (16, 8), PAPER),
        ("Soft", "#edf3ff", "#d5e2fc", "#e0ebff", "#cfe0ff", "#1e46b0", (14, 7), PAPER),
        ("Plain", PAPER, "#cdd8e8", "#f3f7fe", "#e5eefc", INK, (14, 7), PAPER),
        ("Danger", PAPER, "#f0b8c5", "#fff2f5", "#fde4ea", ERROR, (14, 7), PAPER),
        ("Link", PAPER, PAPER, "#eef3ff", "#dfeaff", "#264da8", (8, 4), PAPER),
        ("SurfaceLink", SURFACE, SURFACE, "#e5eeff", "#d5e4ff", "#264da8", (8, 4), SURFACE),
    ):
        element = name + ".surface"
        if element in style.element_names():
            continue
        style.element_create(
            element,
            "image",
            shape(face, edge, bg),
            ("disabled", shape("#f2f4f8", "#e5eaf2", bg)),
            ("pressed", shape(down, down, bg)),
            ("active", shape(over, over, bg)),
            ("focus", shape(face, "#6b93ff", bg)),
            border=max(6, px(8)),
            padding=0,
            sticky="nsew",
        )
        key = name + ".TButton"
        style.layout(
            key,
            [
                (
                    element,
                    {
                        "sticky": "nsew",
                        "children": [
                            (
                                "Button.padding",
                                {
                                    "sticky": "nsew",
                                    "children": [("Button.label", {"sticky": "nsew"})],
                                },
                            )
                        ],
                    },
                )
            ],
        )
        style.configure(
            key,
            foreground=color,
            anchor="center",
            font=(FONT, -px(13), "bold" if name == "Primary" else "normal"),
            padding=(px(pad[0]), px(pad[1])),
            width=0,
        )
        style.map(key, foreground=[("disabled", "#8e9bb0")])

    # Modern antialiased Checkbutton & Radiobutton styles (eliminates legacy Tk black X)
    ind_size = max(16, px(17))

    def register_indicator(prefix: str, bg: str):
        cb_el = f"{prefix}.cb.ind"
        rb_el = f"{prefix}.rb.ind"
        if cb_el not in style.element_names():
            imgs = [
                ImageTk.PhotoImage(_draw_checkbox(ind_size, False, False, bg)),
                ImageTk.PhotoImage(_draw_checkbox(ind_size, True, False, bg)),
                ImageTk.PhotoImage(_draw_checkbox(ind_size, False, True, bg)),
                ImageTk.PhotoImage(_draw_checkbox(ind_size, True, True, bg)),
            ]
            root.ui_images.extend(imgs)
            style.element_create(
                cb_el,
                "image",
                imgs[0],
                ("selected", "disabled", imgs[3]),
                ("disabled", imgs[2]),
                ("selected", imgs[1]),
                sticky="",
            )
        if rb_el not in style.element_names():
            rimgs = [
                ImageTk.PhotoImage(_draw_radio(ind_size, False, False, bg)),
                ImageTk.PhotoImage(_draw_radio(ind_size, True, False, bg)),
                ImageTk.PhotoImage(_draw_radio(ind_size, False, True, bg)),
                ImageTk.PhotoImage(_draw_radio(ind_size, True, True, bg)),
            ]
            root.ui_images.extend(rimgs)
            style.element_create(
                rb_el,
                "image",
                rimgs[0],
                ("selected", "disabled", rimgs[3]),
                ("disabled", rimgs[2]),
                ("selected", rimgs[1]),
                sticky="",
            )

        for style_name, bold in ((f"{prefix}.TCheckbutton", False), (f"{prefix}Bold.TCheckbutton", True)):
            style.layout(
                style_name,
                [
                    (
                        "Checkbutton.padding",
                        {
                            "sticky": "nswe",
                            "children": [
                                (cb_el, {"side": "left", "sticky": ""}),
                                ("Checkbutton.label", {"side": "left", "sticky": "nswe"}),
                            ],
                        },
                    )
                ],
            )
            style.configure(
                style_name,
                background=bg,
                foreground=INK,
                font=(FONT, -px(13), "bold" if bold else "normal"),
                padding=(0, px(3)),
            )
            style.map(style_name, background=[("active", bg)], foreground=[("disabled", "#8e9bb0")])

        rb_style = f"{prefix}.TRadiobutton"
        style.layout(
            rb_style,
            [
                (
                    "Radiobutton.padding",
                    {
                        "sticky": "nswe",
                        "children": [
                            (rb_el, {"side": "left", "sticky": ""}),
                            ("Radiobutton.label", {"side": "left", "sticky": "nswe"}),
                        ],
                    },
                )
            ],
        )
        style.configure(
            rb_style,
            background=bg,
            foreground=INK,
            font=(FONT, -px(13)),
            padding=(0, px(4)),
        )
        style.map(rb_style, background=[("active", bg)], foreground=[("disabled", "#8e9bb0")])

    register_indicator("ModernPaper", PAPER)
    register_indicator("ModernSurface", SURFACE)

    # Consistent Entry & Combobox styling
    style.configure(
        "Modern.TEntry",
        fieldbackground=PAPER,
        foreground=INK,
        bordercolor="#c8d4e5",
        lightcolor=BLUE,
        darkcolor="#c8d4e5",
        padding=(px(8), px(6)),
        font=(FONT, -px(13)),
    )
    style.map("Modern.TEntry", bordercolor=[("focus", BLUE)], fieldbackground=[("disabled", "#f2f4f8")])
    style.configure(
        "Modern.TCombobox",
        fieldbackground=PAPER,
        background=PAPER,
        foreground=INK,
        bordercolor="#c8d4e5",
        arrowcolor=SUB_INK,
        padding=(px(6), px(5)),
        font=(FONT, -px(12)),
    )


class ScrollBody(tk.Frame):
    """Scrollable container that only activates and shows scrollbar when content overflows."""

    def __init__(self, parent, bg=PAPER):
        super().__init__(parent, bg=bg)
        self.canvas = tk.Canvas(self, bg=bg, highlightthickness=0, bd=0)
        self.bar = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview, style="Modern.Vertical.TScrollbar")
        self.canvas.pack(side="left", fill="both", expand=True)
        self.canvas.configure(yscrollcommand=self.bar.set)
        self.body = tk.Frame(self.canvas, bg=bg)
        self._item = self.canvas.create_window((0, 0), window=self.body, anchor="nw")
        self._bar_visible = False

        def sync_scroll(_event=None):
            if not self.winfo_exists():
                return
            bbox = self.canvas.bbox("all")
            if not bbox:
                return
            self.canvas.configure(scrollregion=bbox)
            content_h = bbox[3] - bbox[1]
            view_h = self.canvas.winfo_height()
            overflow = view_h > 1 and content_h > view_h + 2
            if overflow and not self._bar_visible:
                self.bar.pack(side="right", fill="y")
                self._bar_visible = True
            elif not overflow and self._bar_visible:
                self.bar.pack_forget()
                self._bar_visible = False
                self.canvas.yview_moveto(0.0)

        def on_canvas_configure(event):
            self.canvas.itemconfigure(self._item, width=event.width)
            sync_scroll()

        self.body.bind("<Configure>", sync_scroll)
        self.canvas.bind("<Configure>", on_canvas_configure)

        def wheel(event):
            if not self.winfo_exists() or not self._bar_visible or not event.delta:
                return
            widget = self.winfo_containing(event.x_root, event.y_root)
            if widget and str(widget).startswith(str(self)):
                steps = max(1, abs(event.delta) // 120)
                direction = -1 if event.delta > 0 else 1
                self.canvas.yview_scroll(direction * steps, "units")

        toplevel = parent.winfo_toplevel()
        self._wheel_bind = toplevel.bind("<MouseWheel>", wheel, add="+")

        def _cleanup_wheel(event):
            if event.widget is self and self._wheel_bind:
                try:
                    if toplevel.winfo_exists():
                        toplevel.unbind("<MouseWheel>", self._wheel_bind)
                except tk.TclError:
                    pass
                self._wheel_bind = None

        self.bind("<Destroy>", _cleanup_wheel, add="+")


def open_help_dialog(app):
    """Clear shortcut cheat-sheet, data location and about dialog."""
    win = tk.Toplevel(app.root)
    win.title(f"{APP_NAME} · 快捷键与关于")
    win.configure(bg=PAPER)
    scale = min(app.root.winfo_fpixels("1i") / 96, 1.4)
    px = lambda n: round(n * scale)
    win.transient(app.root)
    win.grab_set()

    footer = tk.Frame(win, bg=PAPER)
    footer.pack(side="bottom", fill="x")
    tk.Frame(footer, bg=LINE, height=1).pack(fill="x")
    act = tk.Frame(footer, bg=PAPER)
    act.pack(fill="x", padx=px(20), pady=px(12))
    tk.Label(
        act,
        text=f"{APP_NAME} v{APP_VERSION} ({APP_BUILD}) · {APP_SUBTITLE}",
        bg=PAPER,
        fg=MUTED,
        font=(FONT, -px(11)),
    ).pack(side="left")
    ttk.Button(act, text="知道了", style="Primary.TButton", command=lambda: (win.grab_release(), win.destroy())).pack(
        side="right"
    )

    head = tk.Frame(win, bg=SKY)
    head.pack(fill="x")
    tk.Label(head, text="快捷键与操作速查", bg=SKY, fg=INK, font=(FONT, -px(17), "bold")).pack(
        anchor="w", padx=px(20), pady=(px(12), px(2))
    )
    tk.Label(
        head,
        text="悬停企业微信消息即可触发，无需先点击激活企微窗口。",
        bg=SKY,
        fg=SUB_INK,
        font=(FONT, -px(12)),
    ).pack(anchor="w", padx=px(20), pady=(0, px(12)))

    body = tk.Frame(win, bg=PAPER)
    body.pack(fill="both", expand=True, padx=px(20), pady=px(14))

    rows = (
        ("Ctrl + Alt + E", "一键导出合并聊天记录卡片", "鼠标悬停在企微原会话的「聊天记录」卡片上按快捷键，松开按键稍候即可。"),
        ("Ctrl + Alt + Shift + E", "导出刚手动复制的整卡", "在原会话右键整张卡片点击「复制」，2 分钟内按此键或点主界面按钮。"),
        ("Ctrl + Alt + F8 / F9", "导出普通聊天连续区间", "自动识别或选择企微账号后，悬停首条按 F8 标起点，滚动后悬停末条按 F9 标终点。"),
        ("Ctrl + Alt + F10", "随时安全取消当前任务", "首次导出取消会保留已导出的部分；补全取消不破坏原完整清单。"),
    )
    for key, title, desc in rows:
        item = tk.Frame(body, bg=SURFACE, highlightthickness=1, highlightbackground=LINE)
        item.pack(fill="x", pady=(0, px(8)))
        inner = tk.Frame(item, bg=SURFACE)
        inner.pack(fill="x", padx=px(12), pady=px(8))
        top = tk.Frame(inner, bg=SURFACE)
        top.pack(fill="x")
        cap = tk.Frame(top, bg=PAPER, highlightthickness=1, highlightbackground=SKY_BORDER)
        cap.pack(side="left")
        tk.Label(cap, text=key, bg=PAPER, fg=BLUE, font=(FONT, -px(11), "bold"), padx=px(7), pady=px(1)).pack()
        tk.Label(top, text=title, bg=SURFACE, fg=INK, font=(FONT, -px(13), "bold")).pack(side="left", padx=(px(10), 0))
        tk.Label(
            inner, text=desc, bg=SURFACE, fg=MUTED, font=(FONT, -px(11)), wraplength=px(490), justify="left", anchor="w"
        ).pack(fill="x", pady=(px(4), 0))

    about = tk.Frame(body, bg=SKY, highlightthickness=1, highlightbackground=SKY_BORDER)
    about.pack(fill="x", pady=(px(4), 0))
    about_inner = tk.Frame(about, bg=SKY)
    about_inner.pack(fill="x", padx=px(12), pady=px(8))
    data_home = str(getattr(getattr(app, "service", None), "home", ""))
    tk.Label(
        about_inner,
        text=f"关于 {APP_NAME}：独立本地工具，非腾讯/企业微信官方软件；全程本机处理，不上传聊天数据。",
        bg=SKY,
        fg=SUB_INK,
        font=(FONT, -px(11)),
        wraplength=px(490),
        justify="left",
        anchor="w",
    ).pack(fill="x")
    if data_home:
        tk.Label(
            about_inner,
            text=f"当前数据目录：{data_home}",
            bg=SKY,
            fg=MUTED,
            font=(FONT, -px(10)),
            wraplength=px(490),
            justify="left",
            anchor="w",
        ).pack(fill="x", pady=(px(3), 0))

    tips = (
        "常见提示：① 不支持在「转发消息详情」子窗口直接导出，请回到原会话悬停卡片；"
        "② 如企业微信以管理员权限运行，请以相同权限启动本工具。"
    )
    tk.Label(body, text=tips, bg=PAPER, fg=SUB_INK, font=(FONT, -px(11)), wraplength=px(520), justify="left", anchor="w").pack(
        fill="x", pady=(px(4), 0)
    )

    win.bind("<Escape>", lambda _e: (win.grab_release(), win.destroy()))
    win.protocol("WM_DELETE_WINDOW", lambda: (win.grab_release(), win.destroy()))
    win.update_idletasks()
    center_window(win, app.root, px(570), max(px(450), win.winfo_reqheight() + px(10)))


def build(app):
    root = app.root
    isolated = os.environ.get("WECOM_DISABLE_HOTKEYS") == "1"
    root.title(f"{APP_NAME} · v{APP_VERSION}")
    root.configure(bg=CANVAS)
    scale = min(root.winfo_fpixels("1i") / 96, 1.5)
    px = lambda n: round(n * scale)
    app.px = px
    _button_styles(root, px)

    win_w = min(px(780), root.winfo_screenwidth() - 60)
    win_h = min(px(620), root.winfo_screenheight() - 80)
    root.minsize(min(px(660), root.winfo_screenwidth() - 60), min(px(520), root.winfo_screenheight() - 80))

    icon = resource_path("tool-icon.ico")
    if icon.exists():
        root.iconbitmap(default=str(icon))

    def label(parent, text="", size=13, color=INK, bold=False, **kw):
        return tk.Label(
            parent,
            text=text,
            bg=parent["bg"],
            fg=color,
            font=(FONT, -px(size), "bold" if bold else "normal"),
            anchor="w",
            justify="left",
            padx=0,
            pady=0,
            bd=0,
            **kw,
        )

    def button(parent, text, command, style="Plain"):
        return ttk.Button(parent, text=text, command=command, style=style + ".TButton", cursor="hand2")

    def keycap(parent, text):
        cap = tk.Frame(parent, bg=PAPER, highlightthickness=1, highlightbackground=SKY_BORDER)
        cap.pack(side="left")
        label(cap, text, 11, BLUE, bold=True).pack(padx=px(7), pady=px(2))
        return cap

    # 1. Top Brand & Status Header
    header_wrap = tk.Frame(root, bg=PAPER)
    header_wrap.pack(fill="x")
    header = tk.Frame(header_wrap, bg=SKY)
    header.pack(fill="x")
    tk.Frame(header_wrap, bg=SKY_BORDER, height=1).pack(fill="x")

    art = resource_path("wecom_bulk", "nap.png")
    if art.exists():
        with Image.open(art) as original:
            original.thumbnail((px(126), px(88)), Image.Resampling.LANCZOS)
            root.illustration = ImageTk.PhotoImage(original)
            small = original.copy()
            small.thumbnail((px(92), px(64)), Image.Resampling.LANCZOS)
            root.small_illustration = ImageTk.PhotoImage(small)
        tk.Label(header, image=root.illustration, bg=SKY).pack(side="right", padx=(0, px(22)), pady=px(10))

    intro = tk.Frame(header, bg=SKY)
    intro.pack(side="left", fill="x", expand=True, padx=(px(24), px(12)), pady=px(14))
    title_row = tk.Frame(intro, bg=SKY)
    title_row.pack(fill="x")
    label(title_row, APP_NAME, 20, INK, bold=True).pack(side="left")

    ver_box, _ = pill_badge(title_row, f"v{APP_VERSION}", fg=BLUE, bg=PAPER, px=px, bold=True)
    ver_box.pack(side="left", padx=(px(10), 0), pady=(px(2), 0))

    app.indicator_box = tk.Frame(title_row, bg=PAPER if isolated else INFO_BG)
    app.indicator_box.pack(side="left", padx=(px(8), 0), pady=(px(2), 0))
    app.indicator = tk.Label(
        app.indicator_box,
        text="● 快捷键隔离中" if isolated else "● 正在连接快捷键",
        bg=app.indicator_box["bg"],
        fg=MUTED,
        font=(FONT, -px(11), "bold"),
        padx=px(8),
        pady=px(2),
    )
    app.indicator.pack()

    label(
        intro,
        "企业微信聊天资料导出与本地管理工具 · 全程本地处理，正文不经 OCR。",
        12,
        SUB_INK,
        wraplength=px(500),
    ).pack(anchor="w", pady=(px(6), 0))

    # 2. Fixed Bottom Toolbar
    footer_wrap = tk.Frame(root, bg=PAPER)
    footer_wrap.pack(side="bottom", fill="x")
    tk.Frame(footer_wrap, bg=LINE, height=1).pack(fill="x")
    footer = tk.Frame(footer_wrap, bg=PAPER)
    footer.pack(fill="x", padx=px(18), pady=px(8))
    app.output_button = button(footer, "导出目录", app.set_output, "Link")
    app.output_button.pack(side="left")
    app.cache_button = button(footer, "缓存位置", app.set_cache, "Link")
    app.cache_button.pack(side="left", padx=(px(2), 0))
    app.settings_button = button(footer, "扩展设置", app.open_settings, "Link")
    app.settings_button.pack(side="left", padx=(px(2), 0))
    app.help_button = button(footer, "快捷键说明", app.open_help, "Link")
    app.help_button.pack(side="left", padx=(px(2), 0))
    app.output_label = tk.StringVar(value=app.service.settings["output"])

    # Upgraded Log Window (centered, toolbar with copy/open/clear)
    history = tk.Toplevel(root)
    history.withdraw()
    history.title("运行记录")
    history.configure(bg=PAPER)
    history.protocol("WM_DELETE_WINDOW", history.withdraw)
    history.bind("<Escape>", lambda _e: history.withdraw())

    log_bar = tk.Frame(history, bg=SURFACE)
    log_bar.pack(fill="x")
    tk.Frame(history, bg=LINE, height=1).pack(fill="x")
    tk.Label(log_bar, text="本次会话运行日志", bg=SURFACE, fg=INK, font=(FONT, -px(13), "bold")).pack(
        side="left", padx=px(14), pady=px(10)
    )

    def copy_log():
        content = app.log.get("1.0", "end-1c")
        try:
            root.clipboard_clear()
            root.clipboard_append(content)
        except tk.TclError as exc:
            app.note(f"无法复制到剪贴板：{exc}")

    def open_log_dir():
        try:
            app.service.state.mkdir(parents=True, exist_ok=True)
            os.startfile(app.service.state)
        except OSError as exc:
            app.note(f"无法打开日志目录：{exc}")

    def clear_log_view():
        app.log.configure(state="normal")
        app.log.delete("1.0", "end")
        app.log.configure(state="disabled")

    ttk.Button(log_bar, text="清空视图", style="SurfaceLink.TButton", command=clear_log_view, cursor="hand2").pack(
        side="right", padx=(0, px(10))
    )
    ttk.Button(log_bar, text="打开日志目录", style="SurfaceLink.TButton", command=open_log_dir, cursor="hand2").pack(
        side="right"
    )
    ttk.Button(log_bar, text="复制全部", style="SurfaceLink.TButton", command=copy_log, cursor="hand2").pack(
        side="right"
    )

    log_wrap = tk.Frame(history, bg=PAPER)
    log_wrap.pack(fill="both", expand=True)
    log_scroll = ttk.Scrollbar(log_wrap, orient="vertical", style="Modern.Vertical.TScrollbar")
    log_scroll.pack(side="right", fill="y")
    app.log = tk.Text(
        log_wrap,
        wrap="word",
        font=(FONT, -px(12)),
        bg=PAPER,
        fg=INK,
        relief="flat",
        padx=px(16),
        pady=px(12),
        spacing3=px(4),
        yscrollcommand=log_scroll.set,
        state="disabled",
    )
    app.log.pack(fill="both", expand=True)
    log_scroll.configure(command=app.log.yview)

    def show_history():
        history.deiconify()
        center_window(history, root, px(680), px(400))
        history.lift()

    button(footer, "运行记录", show_history, "Link").pack(side="right")
    label(footer, f"Build {APP_BUILD}", 11, "#94a3b8").pack(side="right", padx=(px(4), px(6)))

    path_entry = tk.Entry(
        footer,
        textvariable=app.output_label,
        state="readonly",
        relief="flat",
        readonlybackground=PAPER,
        fg=MUTED,
        font=(FONT, -px(11)),
        width=8,
    )
    path_entry.pack(side="left", fill="x", expand=True, padx=px(10))

    # 3. Scrollable Main Canvas (2 structured workflow areas)
    scroll = ScrollBody(root, CANVAS)
    scroll.pack(fill="both", expand=True, padx=px(20), pady=(px(12), px(10)))

    # --- Area 1: Dual-Mode Capture Cards (side-by-side) ---
    modes_row = tk.Frame(scroll.body, bg=CANVAS)
    modes_row.pack(fill="x")
    modes_row.columnconfigure(0, weight=52, uniform="modes")
    modes_row.columnconfigure(1, weight=48, uniform="modes")

    # Left Card: Merged Chat Record (Primary Mode)
    merged_card = tk.Frame(modes_row, bg=PAPER, highlightthickness=1, highlightbackground=LINE)
    merged_card.grid(row=0, column=0, sticky="nsew", padx=(0, px(6)))
    mc = tk.Frame(merged_card, bg=PAPER)
    mc.pack(fill="both", expand=True, padx=px(16), pady=px(13))
    m_head = tk.Frame(mc, bg=PAPER)
    m_head.pack(fill="x")
    label(m_head, "合并聊天记录导出", 14, INK, bold=True).pack(side="left")
    rec_tag, _ = pill_badge(m_head, "推荐", fg=BLUE, bg=INFO_BG, px=px, bold=True)
    rec_tag.pack(side="left", padx=(px(8), 0))

    m_keys = tk.Frame(mc, bg=PAPER)
    m_keys.pack(anchor="w", pady=(px(8), px(6)))
    keycap(m_keys, "Ctrl")
    label(m_keys, "+", 12, MUTED).pack(side="left", padx=px(4))
    keycap(m_keys, "Alt")
    label(m_keys, "+", 12, MUTED).pack(side="left", padx=px(4))
    keycap(m_keys, "E")
    label(m_keys, "悬停卡片一键导出", 12, BLUE, bold=True).pack(side="left", padx=(px(8), 0))

    label(
        mc,
        "将鼠标停在企微原会话的「聊天记录」卡片上按快捷键即可（无需先点击企微窗口）。",
        12,
        MUTED,
        wraplength=px(330),
    ).pack(anchor="w", pady=(0, px(10)))

    m_foot = tk.Frame(mc, bg=PAPER)
    m_foot.pack(fill="x", side="bottom")
    app.manual_button = button(
        m_foot,
        "导出刚复制的整卡",
        lambda: app.manual(clipboard.GetClipboardSequenceNumber()),
        "Soft",
    )
    app.manual_button.pack(side="left")
    label(m_foot, "备用 Ctrl+Alt+Shift+E", 11, MUTED).pack(side="left", padx=(px(8), 0))

    # Right Card: Ordinary Contiguous Messages Mode
    ord_card = tk.Frame(modes_row, bg=PAPER, highlightthickness=1, highlightbackground=LINE)
    ord_card.grid(row=0, column=1, sticky="nsew", padx=(px(6), 0))
    oc = tk.Frame(ord_card, bg=PAPER)
    oc.pack(fill="both", expand=True, padx=px(16), pady=px(13))
    o_head = tk.Frame(oc, bg=PAPER)
    o_head.pack(fill="x")
    label(o_head, "普通消息区间导出", 14, INK, bold=True).pack(side="left")
    app.ord_badge_box, app.ord_badge_lbl = pill_badge(o_head, "未设账号", fg=WARN, bg=WARN_BG, px=px, bold=True)
    app.ord_badge_box.pack(side="right")

    o_keys = tk.Frame(oc, bg=PAPER)
    o_keys.pack(anchor="w", pady=(px(8), px(6)))
    keycap(o_keys, "Ctrl+Alt+F8")
    label(o_keys, "起点  →", 11, MUTED).pack(side="left", padx=px(5))
    keycap(o_keys, "Ctrl+Alt+F9")
    label(o_keys, "终点", 11, MUTED).pack(side="left", padx=(px(5), 0))

    label(
        oc,
        "悬停首条按 F8 标起点，滚动后悬停末条按 F9 标终点，一次复制区间消息。",
        12,
        MUTED,
        wraplength=px(310),
    ).pack(anchor="w", pady=(0, px(6)))

    app.ord_account_var = tk.StringVar(value="正在识别本机企微账号…")
    app.ord_account_label = label(
        oc,
        size=11,
        color=SUB_INK,
        textvariable=app.ord_account_var,
        wraplength=px(310),
    )
    app.ord_account_label.pack(anchor="w", pady=(0, px(8)))

    o_foot = tk.Frame(oc, bg=PAPER)
    o_foot.pack(fill="x", side="bottom")
    app.ord_account_button = button(o_foot, "选择企微账号", app.set_ordinary_account, "Soft")
    app.ord_account_button.pack(side="left")

    # --- Area 2: Current Export Status, Result Badges, Actions & Supplement ---
    result_card = tk.Frame(scroll.body, bg=PAPER, highlightthickness=1, highlightbackground=LINE)
    result_card.pack(fill="x", pady=(px(12), 0))
    rc = tk.Frame(result_card, bg=PAPER)
    rc.pack(fill="x", padx=px(18), pady=px(14))

    r_top = tk.Frame(rc, bg=PAPER)
    r_top.pack(fill="x")
    label(r_top, "本次导出", 12, MUTED, bold=True).pack(side="left", pady=(px(2), 0))
    label(r_top, "·", 13, LINE, bold=True).pack(side="left", padx=px(8))
    app.status = tk.StringVar(value="等待导出")
    app.summary = tk.StringVar()
    app.headline = label(r_top, size=15, color=INK, bold=True, textvariable=app.status, wraplength=px(540))
    app.headline.pack(side="left")

    # Progress track (shown while busy)
    app.track = tk.Frame(rc, height=px(8), bg=LINE)
    app.bar = ttk.Progressbar(app.track, style="Slim.Horizontal.TProgressbar", maximum=100)
    app.bar.place(relwidth=1, relheight=1)

    # Metric badge row + readable details
    app.badges_row = tk.Frame(rc, bg=PAPER)
    app.badges_row.pack(fill="x", pady=(px(8), 0))
    app.details = label(rc, size=12, color=MUTED, textvariable=app.summary, wraplength=px(660))
    app.details.pack(fill="x", pady=(px(4), 0))
    rc.bind(
        "<Configure>",
        lambda e: [
            app.headline.configure(wraplength=max(200, e.width - px(140))),
            app.details.configure(wraplength=max(240, e.width - px(8))),
        ],
    )

    # Primary & Secondary Action Row
    app.actions = tk.Frame(rc, bg=PAPER)
    app.actions.pack(fill="x", pady=(px(12), 0))
    app.save_button = button(app.actions, "保存与导出设置", app.manage_orders, "Primary")
    app.save_button.pack(side="left")
    app.open_button = button(app.actions, "打开结果", app.open_result, "Plain")
    app.open_button.pack(side="left", padx=(px(10), 0))
    app.project_folder_button = button(app.actions, "打开项目文件夹", app.open_project_folder, "Plain")
    app.project_folder_button.pack(side="left", padx=(px(10), 0))
    app.cancel_button = button(app.actions, "取消处理  Ctrl+Alt+F10", app.request_cancel, "Danger")

    # Integrated Supplement Strip inside the same result card (compact, contextual)
    tk.Frame(rc, bg=LINE, height=1).pack(fill="x", pady=(px(14), px(10)))
    supp_row = tk.Frame(rc, bg=PAPER)
    supp_row.pack(fill="x")
    supp_left = tk.Frame(supp_row, bg=PAPER)
    supp_left.pack(side="left", fill="x", expand=True)
    label(supp_left, "原图与附件补全", 13, INK, bold=True).pack(anchor="w")
    label(supp_left, "在企微点击原图下载后重查缓存，或选择本地文件按 MD5 校验补回。", 11, MUTED).pack(anchor="w", pady=(px(2), 0))
    supp_btns = tk.Frame(supp_row, bg=PAPER)
    supp_btns.pack(side="right", padx=(px(10), 0))
    app.refresh_button = button(supp_btns, "重查缓存 / 继续导出", app.refresh, "Plain")
    app.refresh_button.pack(side="left")
    app.import_button = button(supp_btns, "选择本地原文件…", app.import_files, "Plain")
    app.import_button.pack(side="left", padx=(px(8), 0))

    # Compute exact comfortable height (reserving room for result badge row) so both empty & loaded states have 0 overflow
    root.update_idletasks()
    needed_h = header_wrap.winfo_reqheight() + scroll.body.winfo_reqheight() + footer_wrap.winfo_reqheight() + px(78)
    max_h = root.winfo_screenheight() - 80
    final_h = min(max(px(560), needed_h), max_h)
    center_window(root, None, win_w, final_h)
