"""Capture one user-copied card. No monitoring and no clipboard modification."""
import argparse
import hashlib
import json
from pathlib import Path
import time

import win32clipboard as clipboard

from wecom_export.probe import process_path
from .export import parse
from .paths import default_home


def capture(output: Path):
    native = clipboard.RegisterClipboardFormat("WeWork Message")
    clipboard.OpenClipboard()
    try:
        owner = clipboard.GetClipboardOwner()
        if not owner or Path(process_path(owner)).name.lower() != "wxwork.exe":
            raise RuntimeError("当前剪贴板不是企业微信原生复制对象；请先在原会话复制整张聊天记录卡片。")
        if not clipboard.IsClipboardFormatAvailable(native):
            raise RuntimeError("剪贴板没有 WeWork Message 格式")
        data = clipboard.GetClipboardData(native)
        if not isinstance(data, bytes) or len(data) > 64 * 1024 * 1024:
            raise RuntimeError("剪贴板对象类型或大小不在验证范围内")
        sequence = clipboard.GetClipboardSequenceNumber()
    finally:
        clipboard.CloseClipboard()
    parsed = parse(data)
    output.mkdir(parents=True, exist_ok=True)
    folder = output / time.strftime("whole-card-%Y%m%d-%H%M%S")
    folder.mkdir(exist_ok=False)
    path = folder / "card.bin"
    path.write_bytes(data)
    report = {"file": path.name, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest(),
              "owner_exe": "WXWork.exe", "clipboard_sequence": sequence, "decoded_entries": len(parsed["messages"])}
    (folder / "capture.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return path, report


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, default=default_home() / "research")
    args = parser.parse_args()
    path, report = capture(args.out)
    print(json.dumps({"path": str(path), **report}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
