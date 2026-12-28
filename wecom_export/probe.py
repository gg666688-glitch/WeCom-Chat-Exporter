"""Read-only UIA and Win32 inventory. Never reads client storage or memory."""
from __future__ import annotations

import argparse
import ctypes
import json
import time
from pathlib import Path

import win32api
import win32gui
import win32process
from pywinauto import Desktop


def process_path(hwnd: int) -> str:
    _, pid = win32process.GetWindowThreadProcessId(hwnd)
    try:
        handle = win32api.OpenProcess(0x1000, False, pid)
        try:
            buffer = ctypes.create_unicode_buffer(32768)
            length = ctypes.c_ulong(len(buffer))
            query = ctypes.WinDLL("kernel32", use_last_error=True).QueryFullProcessImageNameW
            query.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_wchar_p, ctypes.POINTER(ctypes.c_ulong)]
            query.restype = ctypes.c_int
            if not query(int(handle), 0, buffer, ctypes.byref(length)):
                raise ctypes.WinError(ctypes.get_last_error())
            return buffer.value
        finally:
            handle.Close()
    except Exception:
        return ""


def windows() -> list[dict]:
    result = []
    def visit(hwnd, _):
        if win32gui.IsWindowVisible(hwnd) and Path(process_path(hwnd)).name.lower() == "wxwork.exe":
            result.append({"hwnd": hwnd, "title": win32gui.GetWindowText(hwnd),
                           "class": win32gui.GetClassName(hwnd),
                           "rect": win32gui.GetWindowRect(hwnd)})
    win32gui.EnumWindows(visit, None)
    return result


def inspect_window(hwnd: int, limit: int = 2000) -> dict:
    result = {"hwnd": hwnd, "backends": {}}
    for backend in ("win32", "uia"):
        started = time.monotonic()
        items, errors = [], []
        try:
            root = Desktop(backend=backend).window(handle=hwnd).wrapper_object()
            queue = [(root, 0, "0")]
            while queue and len(items) < limit:
                node, depth, key = queue.pop(0)
                try:
                    info = node.element_info
                    rect = info.rectangle
                    row = {"key": key, "depth": depth, "name": info.name,
                           "class": info.class_name,
                           "control_type": getattr(info, "control_type", ""),
                           "automation_id": getattr(info, "automation_id", ""),
                           "rect": [rect.left, rect.top, rect.right, rect.bottom]}
                    if backend == "uia":
                        row["runtime_id"] = list(getattr(info, "runtime_id", []) or [])
                        for pattern in ("text", "value", "scroll", "invoke", "legacy_iaccessible"):
                            try:
                                iface = getattr(node, "iface_" + pattern)
                                row[pattern + "_available"] = True
                                if pattern == "text":
                                    row["document_text"] = iface.DocumentRange.GetText(-1)
                                elif pattern == "value":
                                    row["value"] = iface.CurrentValue
                                elif pattern == "legacy_iaccessible":
                                    row["legacy_name"] = iface.CurrentName
                                    row["legacy_value"] = iface.CurrentValue
                            except Exception:
                                pass
                    items.append(row)
                    if depth < 20:
                        queue.extend((child, depth + 1, f"{key}.{i}")
                                     for i, child in enumerate(node.children()))
                except Exception as exc:
                    errors.append(str(exc))
        except Exception as exc:
            errors.append(str(exc))
        result["backends"][backend] = {"nodes": items, "errors": errors,
            "truncated": bool(queue) if 'queue' in locals() else False,
            "seconds": round(time.monotonic() - started, 3)}
    return result


def main():
    from wecom_bulk.paths import default_home
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, default=default_home() / "diagnostics")
    parser.add_argument("--hwnd", type=int)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    candidates = windows()
    selected = [w for w in candidates if not args.hwnd or w["hwnd"] == args.hwnd]
    report = {"captured_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
              "windows": candidates, "inspections": [inspect_window(w["hwnd"]) for w in selected]}
    path = args.out / time.strftime("probe-%Y%m%d-%H%M%S.json")
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"report": str(path), "windows": candidates,
        "summary": [{"hwnd": r["hwnd"], "backends": {b: {"count": len(v["nodes"]),
        "named": sum(bool(n["name"]) for n in v["nodes"]), "errors": v["errors"],
        "seconds": v["seconds"]} for b, v in r["backends"].items()}}
        for r in report["inspections"]]}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
