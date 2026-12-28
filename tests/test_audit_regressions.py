"""Comprehensive regression tests from the full engineering, hotkey, export, and UI audit."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import queue
import sqlite3
import tempfile
import threading
import time
import tkinter as tk
import unittest
from unittest.mock import patch

from PIL import Image, ImageDraw
import pywintypes

from tests.test_bulk import blob, framed, number, row
from wecom_bulk import acquire, app as app_mod, export as export_mod, paths as paths_mod
from wecom_bulk.orders import Orca
from wecom_bulk.package import build_package, build_standard_zip
from wecom_bulk.project_ui import PendingDialog, ResultDialog, SettingsDialog
from wecom_bulk.projects import Projects
from wecom_bulk.service import Service
from wecom_export.archive import Archive, Asset, Message, safe_name


def _make_card_with_media(own_id: int, img_md5: str, img_size: int, att_name: str, att_md5: str, att_size: int) -> bytes:
    text_rec = row("包含中文、特殊字符 <>&\"' 与表情的测试消息")
    dup_rec = row("重复消息保留测试")
    img_payload = blob(1, img_md5.encode()) + number(4, img_size)
    img_rec = number(1, 101) + number(2, 1796305032) + blob(11, "测试成员B".encode()) + blob(103, img_payload)
    att_payload = blob(1, att_md5.encode()) + blob(2, att_name.encode()) + number(4, att_size)
    att_rec = number(1, 102) + number(2, 1796305033) + blob(11, "测试成员A".encode()) + blob(103, att_payload)
    link_payload = blob(107, number(1, 999) + blob(3, b"https://example.com/spec"))  # non-bytes title edge case
    link_rec = number(1, 103) + number(2, 1796305034) + blob(11, "测试成员C".encode()) + blob(105, link_payload)
    missing_payload = blob(1, b"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa") + number(4, 98765)
    missing_rec = number(1, 104) + number(2, 1796305035) + blob(11, "测试成员B".encode()) + blob(103, missing_payload)
    container = (
        blob(1, text_rec)
        + blob(1, dup_rec)
        + blob(1, dup_rec)
        + blob(1, img_rec)
        + blob(1, att_rec)
        + blob(1, link_rec)
        + blob(1, missing_rec)
        + blob(2, "综合边界测试会话".encode())
    )
    root = number(5, own_id) + number(7, 4) + blob(8, container)
    return framed(root)


class HotkeyAndAcquisitionRegressionTests(unittest.TestCase):
    def test_unfocused_wecom_hover_is_accepted_with_needs_activate(self):
        with patch("win32api.GetCursorPos", return_value=(500, 400)), \
             patch("win32gui.WindowFromPoint", return_value=200), \
             patch("win32gui.GetAncestor", return_value=100), \
             patch("win32gui.GetForegroundWindow", return_value=999), \
             patch("win32gui.GetWindowRect", return_value=(100, 50, 1200, 850)), \
             patch("win32gui.GetClassName", side_effect=lambda h: "WeWorkWindow" if h == 100 else "TkTopLevel"), \
             patch("wecom_bulk.acquire.process_path", side_effect=lambda h: r"C:\WXWork\WXWork.exe" if h == 100 else r"C:\pythonw.exe"):
            target = acquire.target_now()
            self.assertEqual(target["hwnd"], 100)
            self.assertTrue(target["needs_activate"])

    def test_forward_detail_window_gives_clear_guidance_even_when_unfocused(self):
        with patch("win32api.GetCursorPos", return_value=(500, 400)), \
             patch("win32gui.WindowFromPoint", return_value=200), \
             patch("win32gui.GetAncestor", return_value=100), \
             patch("win32gui.GetForegroundWindow", return_value=999), \
             patch("win32gui.GetClassName", side_effect=lambda h: "ForwardMessageWnd" if h == 100 else "TkTopLevel"), \
             patch("wecom_bulk.acquire.process_path", return_value=r"C:\WXWork\WXWork.exe"):
            with self.assertRaisesRegex(acquire.AcquisitionError, "详情窗口暂不支持直接导出"):
                acquire.target_now()

    def test_uipi_elevated_wecom_reports_permission_hint(self):
        with patch("win32api.GetCursorPos", return_value=(500, 400)), \
             patch("win32gui.WindowFromPoint", return_value=200), \
             patch("win32gui.GetAncestor", return_value=100), \
             patch("win32gui.GetForegroundWindow", return_value=100), \
             patch("win32gui.GetClassName", return_value="WeWorkWindow"), \
             patch("wecom_bulk.acquire.process_path", return_value=""):
            with self.assertRaisesRegex(acquire.AcquisitionError, "管理员权限"):
                acquire.target_now()

    def test_open_clipboard_retry_recovers_from_transient_lock(self):
        attempts = [0]

        def flaky_open():
            attempts[0] += 1
            if attempts[0] < 4:
                raise pywintypes.error(5, "OpenClipboard", "Access is denied.")

        with patch("win32clipboard.OpenClipboard", side_effect=flaky_open):
            acquire.open_clipboard_retry(retries=5, delay=0.001)
        self.assertEqual(attempts[0], 4)

    def test_find_copy_row_uses_contrast_fallback_when_first_ocr_misses(self):
        img = Image.new("RGB", (180, 120), "white")

        class FakeOCR:
            def __init__(self):
                self.calls = 0

            def read(self, _pic, scale=4):
                self.calls += 1
                if self.calls == 1:
                    return [{"text": "转发", "x": 4, "y": 10, "right": 50, "bottom": 30}]
                return [
                    {"text": "复制", "x": 4, "y": 10, "right": 50, "bottom": 30},
                    {"text": "转发", "x": 4, "y": 40, "right": 50, "bottom": 60},
                ]

        ocr = FakeOCR()
        matched, _rows = acquire._find_copy_row(img, ocr, scale=1.25)
        self.assertIsNotNone(matched)
        self.assertEqual(matched["text"], "复制")
        self.assertEqual(ocr.calls, 2)

    def test_hotkey_debounce_blocks_rapid_repeats_but_never_cancel(self):
        hk = app_mod.Hotkeys.__new__(app_mod.Hotkeys)
        hk.debounce_seconds = 0.25
        hk._last_fire = {}
        self.assertTrue(hk._should_fire(1))
        self.assertFalse(hk._should_fire(1))
        # Cancel (ident=3) is never debounced
        self.assertTrue(hk._should_fire(3))
        self.assertTrue(hk._should_fire(3))


class ExportBoundaryAndPathTests(unittest.TestCase):
    def test_default_home_respects_env_and_never_requires_d_drive(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.dict(os.environ, {"WECOM_EXPORTER_HOME": tmp}):
                self.assertEqual(paths_mod.default_home(), Path(tmp))
            with patch.dict(os.environ, {"WECOM_EXPORTER_HOME": "", "LOCALAPPDATA": tmp}), \
                 patch.object(paths_mod, "LEGACY_HOME", Path(tmp) / "nonexistent-legacy"):
                self.assertEqual(paths_mod.default_home(), Path(tmp) / "WeComChatExporter")

    def test_safe_name_preserves_extension_for_very_long_chinese_names(self):
        long_name = "超长中文项目图纸说明文档名称" * 10 + ".pdf"
        cleaned = safe_name(long_name, limit=60)
        self.assertLessEqual(len(cleaned), 60)
        self.assertTrue(cleaned.endswith(".pdf"))

    def test_parse_2000_messages_performance_and_order(self):
        big = b"".join(blob(1, row(f"第 {i} 条消息 <>&\"'")) for i in range(2000))
        card = framed(blob(8, big + blob(2, "大记录测试".encode())))
        t0 = time.perf_counter()
        parsed = export_mod.parse(card)
        elapsed = time.perf_counter() - t0
        self.assertEqual(len(parsed["messages"]), 2000)
        self.assertLess(elapsed, 1.5)
        self.assertEqual(parsed["messages"][0]["text"], "第 0 条消息 <>&\"'")
        self.assertEqual(parsed["messages"][-1]["text"], "第 1999 条消息 <>&\"'")

    def test_end_to_end_export_with_cache_mapping_extra_db_import_and_packages(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            base = Path(tmpdir)
            home = base / "home"
            wx_root = base / "WXWork"
            account = wx_root / "123456"
            (account / "CacheMapping").mkdir(parents=True)
            (account / "Cache" / "Image").mkdir(parents=True)
            (account / "Cache" / "File").mkdir(parents=True)

            # Create image and attachment files in cache
            img_path = account / "Cache" / "Image" / "pic.png"
            im = Image.new("RGB", (120, 80), "#c8dafc")
            ImageDraw.Draw(im).rectangle((10, 10, 110, 70), outline="#2c5be0", width=3)
            im.save(img_path)
            img_bytes = img_path.read_bytes()
            img_md5 = hashlib.md5(img_bytes).hexdigest()

            long_att = "测试长文件名含特殊字符_设计方案说明文档" * 4 + ".txt"
            att_path = account / "Cache" / "File" / "spec.txt"
            att_bytes = "附件内容中文测试 12345".encode("utf-8")
            att_path.write_bytes(att_bytes)
            att_md5 = hashlib.md5(att_bytes).hexdigest()

            # Create a decoy non-sqlite .db alongside real CacheMapping sqlite
            (account / "CacheMapping" / "decoy.db").write_bytes(b"encrypted-not-sqlite")
            db_path = account / "CacheMapping" / "cache.db"
            from contextlib import closing
            with closing(sqlite3.connect(db_path)) as conn:
                conn.execute("CREATE TABLE mapping (type INT, key TEXT, file_name TEXT, last_modify_time INT, file_md5 TEXT)")
                conn.execute("INSERT INTO mapping VALUES (2, ?, 'pic.png', 100, ?)", (img_md5, img_md5))
                conn.execute("INSERT INTO mapping VALUES (1, ?, 'spec.txt', 100, ?)", (att_md5, att_md5))
                conn.commit()

            card_bytes = _make_card_with_media(123456, img_md5, len(img_bytes), long_att, att_md5, len(att_bytes))
            svc = Service(home)
            svc.settings["cache_root"] = str(wx_root)
            svc.save_settings()
            job = svc.new_job(card_bytes, {"source": "synthetic_test"})
            result = svc.run(job)
            self.assertEqual(result["outcome"], "completed_with_missing")
            self.assertEqual(result["counts"]["messages"], 7)
            self.assertEqual(result["resource_outcomes"].get("original_md5_and_size_verified"), 2)
            # missing_rec + link_rec (no preview cached) = 2 missing items
            self.assertEqual(len(result["missing"]), 2)

            # Build both AI folder/ZIP and standard ZIP and verify independence
            pkg_out = base / "packages"
            ai_folder = Path(build_package(result["folder"], pkg_out, "folder", name="ai_test"))
            self.assertTrue((ai_folder / "AI阅读入口.md").is_file())
            self.assertTrue((ai_folder / "聊天记录.md").is_file())
            ai_zip = Path(build_package(result["folder"], pkg_out, "zip", name="ai_test_zip"))
            self.assertTrue(ai_zip.is_file())
            std_zip = Path(build_standard_zip(result["folder"], pkg_out, name="std_test_zip"))
            self.assertTrue(std_zip.is_file())

    def test_orca_requires_configured_bot_name(self):
        orca = Orca(command="orca", bot_name="")
        with self.assertRaisesRegex(RuntimeError, "尚未配置目标 Orca Bot 名称"):
            orca.owner()


class DesktopUILayoutRegressionTests(unittest.TestCase):
    def test_main_window_result_dialog_and_pending_dialog_zero_clipping(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            home = Path(tmpdir)
            out = home / "exports"
            out.mkdir(parents=True)
            arch = Archive(out, "UI布局验证会话")
            arch.messages = [Message("0001", "示例成员", "2026-12-28T10:00:00+08:00", "测试正文")]
            rep = arch.finish({"mode": "synthetic"}, "completed")
            (arch.root / "structured_messages.json").write_text("[]", encoding="utf-8")
            (arch.root / "bulk_verification.json").write_text(json.dumps({"resource_outcomes": {}, "resources": []}), encoding="utf-8")

            proj_dir = home / "projects" / "测试项目"
            proj_dir.mkdir(parents=True)
            store = Projects(home)
            p = store.register(proj_dir)
            store.archive(p["id"], arch.root, "hover_native_copy")

            with patch.dict(os.environ, {"WECOM_EXPORTER_HOME": str(home), "WECOM_DISABLE_HOTKEYS": "1"}):
                root = tk.Tk()
                try:
                    application = app_mod.Application(root, service=Service(home), auto_open=False)
                    application.job = {
                        "jobdir": str(home / "state" / "jobs" / "j1"),
                        "result": {
                            "folder": str(arch.root),
                            "outcome": "completed",
                            "counts": rep["counts"],
                            "resource_outcomes": {},
                            "missing": [],
                        },
                    }
                    Path(application.job["jobdir"]).mkdir(parents=True, exist_ok=True)
                    application.update_summary()
                    root.update()
                    root.update_idletasks()

                    # 1. Main window has 0 vertical overflow at default size
                    main_sb = [w for w in root.winfo_children() if w.__class__.__name__ == "ScrollBody"][0]
                    self.assertLessEqual(main_sb.body.winfo_reqheight(), main_sb.canvas.winfo_height() + 2)
                    self.assertFalse(main_sb._bar_visible)

                    # 2. ResultDialog has 0 overflow across modes, and Orca is hidden by default
                    dlg = ResultDialog(application, application.job)
                    self.assertFalse(dlg.orca_visible)
                    for mode in ("last", "other", "new", "none"):
                        dlg.mode.set(mode)
                        dlg.changed()
                        dlg.win.update()
                        dlg.win.update_idletasks()
                        self.assertLessEqual(
                            dlg.scroll.body.winfo_reqheight(),
                            dlg.scroll.canvas.winfo_height() + 2,
                            f"ResultDialog overflowed in mode={mode}",
                        )
                        self.assertFalse(dlg.scroll._bar_visible, f"Unexpected scrollbar in mode={mode}")

                    # 3. PendingDialog bottom action buttons are completely visible inside window bounds & dynamic disable on 0 selected
                    pd = PendingDialog(
                        dlg,
                        [{"id": "b1", "name": "001_资料", "source_kind": "hover_native_copy", "saved_at": time.time()}],
                    )
                    pd.win.update()
                    pd.win.update_idletasks()
                    btns = [
                        w
                        for f in pd.win.winfo_children()
                        for sub in f.winfo_children()
                        for w in sub.winfo_children()
                        if w.__class__.__name__ == "Button"
                    ]
                    self.assertEqual(len(btns), 2)
                    win_bottom = pd.win.winfo_rooty() + pd.win.winfo_height()
                    for b in btns:
                        self.assertLessEqual(b.winfo_rooty() + b.winfo_height(), win_bottom)
                    pd.choices[0][1].set(False)
                    pd._sync_send_label()
                    self.assertEqual(str(pd.send_btn["state"]), "disabled")
                    pd.close()
                    dlg.win.destroy()

                    # 4. SettingsDialog toggles entry state cleanly and persists Orca config
                    sd = SettingsDialog(application)
                    self.assertEqual(str(sd.bot_entry["state"]), "disabled")
                    sd.enabled.set(True)
                    sd._sync_entry()
                    self.assertEqual(str(sd.bot_entry["state"]), "normal")
                    sd.bot_name.set("测试协作Bot")
                    sd.save()
                    reloaded = Service(home)
                    self.assertTrue(reloaded.settings["orca_enabled"])
                    self.assertEqual(reloaded.settings["orca_bot_name"], "测试协作Bot")

                    # 5. HelpDialog & Toast notification render without error
                    application.open_help()
                    help_wins = [w for w in root.winfo_children() if isinstance(w, tk.Toplevel) and "WeCom Desk" in w.title() and "快捷键与关于" in w.title()]
                    self.assertEqual(len(help_wins), 1)
                    help_wins[0].grab_release()
                    help_wins[0].destroy()
                    application.notify_in_background("测试气泡", level="ok", title="测试标题")
                    self.assertTrue(application._notice.winfo_exists())
                    application._notice.destroy()

                    # 6. Open project folder shortcut: valid path opens, missing path reports clear error
                    with patch("os.startfile") as opener:
                        self.assertTrue(application.open_project_folder())
                        opener.assert_called_once_with(proj_dir.resolve())

                    # Missing/moved project folder fails loudly with clear status (never silent)
                    import shutil
                    shutil.rmtree(proj_dir)
                    with patch("os.startfile") as opener:
                        self.assertFalse(application.open_project_folder())
                        opener.assert_not_called()
                        self.assertIn("不存在或已移动", application.status.get())
                finally:
                    application.hotkeys.close()
                    application._close_ocr()
                    root.destroy()

    def test_cli_home_arg_parser(self):
        from wecom_bulk.__main__ import _parse_args
        with patch.dict(os.environ, {}, clear=False):
            _parse_args(["--home", r"C:\Temp\CustomWeComHome", "--no-hotkeys"])
            self.assertEqual(os.environ.get("WECOM_EXPORTER_HOME"), r"C:\Temp\CustomWeComHome")
            self.assertEqual(os.environ.get("WECOM_DISABLE_HOTKEYS"), "1")


if __name__ == "__main__":
    unittest.main()
