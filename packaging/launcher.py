"""PyInstaller entry point for WeCom Desk (onedir windowed build)."""
from __future__ import annotations

import sys

from wecom_bulk.__main__ import main


if __name__ == "__main__":
    main(sys.argv[1:])
