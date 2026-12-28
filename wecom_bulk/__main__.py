import argparse
import ctypes
import os
import sys

ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))


def _parse_args(argv=None):
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--home", default=None)
    parser.add_argument("--no-hotkeys", action="store_true")
    args, _ = parser.parse_known_args(argv)
    if args.home:
        os.environ["WECOM_EXPORTER_HOME"] = args.home
    if args.no_hotkeys:
        os.environ["WECOM_DISABLE_HOTKEYS"] = "1"
    return args


if __name__ == "__main__":
    _parse_args(sys.argv[1:])
    try:
        from .app import run
        run()
    except Exception as exc:
        import traceback
        from .paths import default_home
        path = default_home() / "state"
        path.mkdir(parents=True, exist_ok=True)
        (path / "startup-error.log").write_text(traceback.format_exc(), encoding="utf-8")
        ctypes.windll.user32.MessageBoxW(None, str(exc) + "\n详见 " + str(path / "startup-error.log"), "批量导出工具启动失败", 0x10)
        raise
