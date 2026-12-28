"""Bounded manual research harness for the explicitly selected record window."""
import argparse
import ctypes
import json
from pathlib import Path
import time

ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))

import win32clipboard as clipboard
import win32gui
from pywinauto import Desktop, mouse

from .probe import process_path


def read_clipboard():
    result = []
    clipboard.OpenClipboard()
    try:
        fmt = 0
        while True:
            fmt = clipboard.EnumClipboardFormats(fmt)
            if not fmt:
                break
            try:
                name = clipboard.GetClipboardFormatName(fmt)
            except Exception:
                name = str(fmt)
            row = {"format": fmt, "name": name}
            try:
                value = clipboard.GetClipboardData(fmt)
                if isinstance(value, bytes):
                    row["text"] = value.decode("utf-8", errors="replace")
                    row["bytes"] = len(value)
                elif isinstance(value, (str, tuple)):
                    row["value"] = value
                else:
                    row["type"] = type(value).__name__
            except Exception as exc:
                row["error"] = str(exc)
            result.append(row)
    finally:
        clipboard.CloseClipboard()
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("hwnd", type=int)
    parser.add_argument("action", choices=["capture", "key", "right", "click", "scroll", "msaa", "clipboard"])
    parser.add_argument("--key")
    parser.add_argument("--x", type=int, default=100)
    parser.add_argument("--y", type=int, default=100)
    parser.add_argument("--amount", type=int, default=-4)
    parser.add_argument("--repeat", type=int, default=1)
    args = parser.parse_args()
    if Path(process_path(args.hwnd)).name.lower() != "wxwork.exe":
        raise RuntimeError("Target is not WeCom")
    from wecom_bulk.paths import default_home
    output = default_home() / "diagnostics"
    output.mkdir(parents=True, exist_ok=True)
    root = Desktop(backend="win32").window(handle=args.hwnd).wrapper_object()
    if args.action == "msaa":
        from .msaa import inspect
        value = inspect(args.hwnd)
        path = output / f"msaa-{args.hwnd}.json"
        path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps({"path": str(path), "nodes": len(value["nodes"]), "errors": value["errors"]}))
        return
    if args.action != "clipboard":
        root.restore()
        root.set_focus()
        time.sleep(.3)
        if win32gui.GetForegroundWindow() != args.hwnd:
            raise RuntimeError("Target did not gain focus")
    if args.action == "key":
        root.type_keys(args.key, set_foreground=False)
    elif args.action in ("click", "right"):
        root.click_input(button="right" if args.action == "right" else "left", coords=(args.x, args.y))
    elif args.action == "scroll":
        rect = root.rectangle()
        for _ in range(args.repeat):
            mouse.scroll(coords=(rect.left + args.x, rect.top + args.y), wheel_dist=args.amount)
            time.sleep(.04)
    time.sleep(.35)
    if args.action == "clipboard":
        value = read_clipboard()
        path = output / f"clipboard-{time.time_ns()}.json"
        path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps({"path": str(path), "formats": [{"name": r["name"], "length": len(str(r.get("value", r.get("text", ""))))} for r in value]}))
    else:
        path = output / f"view-{time.time_ns()}.png"
        root.capture_as_image().save(path)
        rect = root.rectangle()
        print(json.dumps({"path": str(path), "rect": [rect.left, rect.top, rect.right, rect.bottom], "hwnd": args.hwnd}))


if __name__ == "__main__":
    main()
