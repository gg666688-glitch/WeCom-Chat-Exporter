# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller onedir specification for WeCom Desk v1.0.0 (Windows x64)."""

from pathlib import Path
from PyInstaller.utils.hooks import collect_data_files, collect_submodules

SPEC_DIR = Path(SPECPATH).resolve()
ROOT_DIR = SPEC_DIR.parent

# Static application resources (placed under _internal/ in PyInstaller 6 onedir layout)
app_datas = [
    (str(ROOT_DIR / "tool-icon.ico"), "."),
    (str(ROOT_DIR / "wecom_bulk" / "nap.png"), "wecom_bulk"),
    (str(ROOT_DIR / "wecom_export" / "ocr.ps1"), "wecom_export"),
]
# Windows Python zoneinfo requires tzdata IANA files at runtime (ZoneInfo("Asia/Taipei"))
app_datas += collect_data_files("tzdata")

hidden_imports = sorted(
    set(
        collect_submodules("wecom_bulk")
        + [
            "wecom_export",
            "wecom_export.archive",
            "wecom_export.ocr",
            "wecom_export.probe",
            # pywin32 / COM / Shell
            "pywintypes",
            "pythoncom",
            "win32api",
            "win32clipboard",
            "win32con",
            "win32gui",
            "win32process",
            "win32com",
            "win32com.shell",
            "win32com.shell.shell",
            "win32com.shell.shellcon",
            # comtypes
            "comtypes",
            "comtypes.automation",
            "comtypes.client",
            "comtypes.stream",
            # pywinauto (win32 backend)
            "pywinauto",
            "pywinauto.application",
            "pywinauto.controls",
            "pywinauto.controls.win32_controls",
            "pywinauto.keyboard",
            "pywinauto.mouse",
            "pywinauto.win32functions",
            "pywinauto.win32structures",
            # Imaging & timezone
            "PIL.Image",
            "PIL.ImageChops",
            "PIL.ImageDraw",
            "PIL.ImageOps",
            "PIL.ImageTk",
            "zoneinfo",
            "tzdata",
        ]
    )
)

excluded_modules = [
    # numpy is only used by optional developer CLI wecom_export/verify.py --visual
    "numpy",
    "scipy",
    "matplotlib",
    "pandas",
    "pytest",
]

a = Analysis(
    [str(SPEC_DIR / "launcher.py")],
    pathex=[str(ROOT_DIR)],
    binaries=[],
    datas=app_datas,
    hiddenimports=hidden_imports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excluded_modules,
    noarchive=False,
    optimize=0,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="WeComDesk",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=str(ROOT_DIR / "tool-icon.ico"),
    version=str(SPEC_DIR / "version_info.txt"),
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="WeComDesk",
)
