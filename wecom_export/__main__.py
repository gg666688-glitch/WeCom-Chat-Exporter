import ctypes
ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))

import argparse
from pathlib import Path
import sys


def main():
    from wecom_bulk.paths import default_home
    parser = argparse.ArgumentParser(description="企业微信已打开合并记录本地导出")
    parser.add_argument("--hwnd", type=int)
    parser.add_argument("--max-pages", type=int, default=200)
    parser.add_argument("--out", type=Path, default=default_home() / "exports")
    parser.add_argument("--no-open", action="store_true")
    parser.add_argument("--gui", action="store_true")
    args = parser.parse_args()
    if args.gui or args.hwnd is None:
        from .app import run
        run(args.out)
    else:
        from .exporter import Exporter
        _, report = Exporter(args.out, max_pages=args.max_pages).run(args.hwnd, activate=True, open_folder=not args.no_open)
        print("RESULT " + str(report["counts"]))
        if report["outcome"] in ("cancelled", "partial"):
            sys.exit(2)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        import traceback
        from wecom_bulk.paths import default_home
        folder = default_home()
        folder.mkdir(parents=True, exist_ok=True)
        log_path = folder / "startup-error.log"
        log_path.write_text(traceback.format_exc(), encoding="utf-8")
        ctypes.windll.user32.MessageBoxW(None, str(exc) + f"\n详见 {log_path}", "导出工具启动失败", 0x10)
        raise
