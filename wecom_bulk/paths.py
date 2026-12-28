"""Cross-machine path resolution without hardcoded personal drive letters."""
from __future__ import annotations

import os
from pathlib import Path
import tempfile


LEGACY_HOME = Path(r"D:\WeComExporterData")


def default_home() -> Path:
    """Resolve software data home safely on any Windows machine.

    Priority:
    1. Explicit WECOM_EXPORTER_HOME environment variable.
    2. Existing legacy D:\\WeComExporterData directory (preserves existing user state).
    3. %LOCALAPPDATA%\\WeComChatExporter (or ~/WeComChatExporter fallback).
    """
    env = os.environ.get("WECOM_EXPORTER_HOME", "").strip()
    if env:
        return Path(env)
    try:
        if LEGACY_HOME.exists() and LEGACY_HOME.is_dir():
            return LEGACY_HOME
    except OSError:
        pass
    local_app_data = os.environ.get("LOCALAPPDATA", "").strip()
    if local_app_data:
        return Path(local_app_data) / "WeComChatExporter"
    return Path.home() / "WeComChatExporter"


def ocr_temp_root(home: Path | None = None) -> Path:
    """Return a guaranteed writable temporary root for short-lived OCR images."""
    base = (Path(home) / "state" / "tmp") if home else (Path(tempfile.gettempdir()) / "wecom-exporter-ocr")
    try:
        base.mkdir(parents=True, exist_ok=True)
        return base
    except OSError:
        fallback = Path(tempfile.gettempdir())
        fallback.mkdir(parents=True, exist_ok=True)
        return fallback


def debug_dir(home: Path | None = None) -> Path:
    """Return a writable directory for optional failure diagnostics."""
    base = (Path(home) if home else default_home()) / "state" / "debug"
    base.mkdir(parents=True, exist_ok=True)
    return base
