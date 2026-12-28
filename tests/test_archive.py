import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from wecom_export.archive import Archive, Asset, Message, overlap_merge, safe_name


class ArchiveTests(unittest.TestCase):
    def test_repeated_messages_are_not_globally_deduplicated(self):
        values, n = overlap_merge(["甲:好", "甲:好", "乙:收到"], ["乙:收到", "甲:好", "甲:好"])
        self.assertEqual(n, 1)
        self.assertEqual(values, ["甲:好", "甲:好", "乙:收到", "甲:好", "甲:好"])

    def test_no_overlap_is_explicit(self):
        self.assertEqual(overlap_merge(["a"], ["b"]), (["a", "b"], 0))

    def test_original_bytes_nested_messages_and_relative_links(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            source = base / "图 #1.png"
            data = bytes(range(256)) * 5
            source.write_bytes(data)
            archive = Archive(base / "out", "CON")
            asset = Asset("image", "原图", provenance="native_save")
            archive.save_asset(source, asset, "m1")
            archive.messages = [Message("m1", "甲", "12:00", "第一行\n第二行", assets=[asset],
                                        children=[Message("m1.1", None, None, "嵌套")])]
            report = archive.finish({"version": "test"}, "partial")
            saved = archive.root / asset.path
            self.assertEqual(saved.read_bytes(), data)
            self.assertEqual(asset.sha256, hashlib.sha256(data).hexdigest())
            self.assertEqual(report["counts"]["messages"], 2)
            markdown = (archive.root / "聊天记录.md").read_text(encoding="utf-8")
            self.assertIn("images/", markdown)
            self.assertIn("%23", markdown)
            self.assertNotIn(str(source), markdown)
            self.assertEqual(json.loads((archive.root / "manifest.json").read_text(encoding="utf-8"))["coverage"], "unverified")

    def test_unavailable_asset_is_not_success(self):
        with tempfile.TemporaryDirectory() as directory:
            archive = Archive(Path(directory), "test")
            archive.messages = [Message("1", None, None, "[图片]", assets=[Asset("image", "未取到")])]
            report = archive.finish({}, "partial")
            self.assertEqual(report["counts"]["assets_success"], 0)
            self.assertEqual(report["counts"]["assets_unavailable"], 1)

    def test_windows_names(self):
        for name in ["CON", "nul.txt", "../", "a:b?c", ""]:
            self.assertNotRegex(safe_name(name), r'[<>:"/\\|?*]')


if __name__ == "__main__":
    unittest.main()
