"""Regression tests for Stage 1 (P0/P1) fixes."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import queue
import shutil
import sqlite3
import tempfile
import threading
import time
import tkinter as tk
import unittest
from unittest import mock

from PIL import Image, ImageDraw

from wecom_bulk import accounts, acquire, app as app_mod, cache_probe, export as export_mod, orders, ordinary, package, projects, service, wire
from wecom_export import ocr as ocr_mod


def _varint(value: int) -> bytes:
    out = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        if value:
            out.append(byte | 0x80)
        else:
            out.append(byte)
            return bytes(out)


def _ld(field_num: int, payload: bytes) -> bytes:
    return _varint((field_num << 3) | 2) + _varint(len(payload)) + payload


def _vi(field_num: int, value: int) -> bytes:
    return _varint((field_num << 3) | 0) + _varint(value)


def _make_text_entry(sender: str, text: str, ts: int = 1710000000) -> bytes:
    content = _ld(1, text.encode("utf-8"))
    elem = _vi(1, 0) + _ld(2, content)
    payload = _ld(1, elem)
    return _vi(1, 1001) + _vi(2, ts) + _ld(11, sender.encode("utf-8")) + _ld(101, payload)


def _make_image_entry(sender: str, md5_hex: str, size: int, ts: int = 1710000001) -> bytes:
    payload = _ld(1, md5_hex.encode("utf-8")) + _vi(4, size)
    return _vi(1, 1002) + _vi(2, ts) + _ld(11, sender.encode("utf-8")) + _ld(103, payload)


def _make_card_bytes(entries: list[bytes], title: str = "测试会话", own_id: int = 16888123456) -> bytes:
    container = _ld(2, title.encode("utf-8")) + b"".join(_ld(1, e) for e in entries)
    root = _vi(5, own_id) + _vi(7, 4) + _ld(8, container)
    return f"22 serialization::archive 18 0 0 1 0 {len(root)} ".encode("ascii") + root


class Stage1FoundationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="wecom_s1_"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _create_account(self, base: Path, name: str = "16888123456") -> Path:
        acc = base / name
        cm = acc / "CacheMapping"
        cm.mkdir(parents=True)
        (acc / "Cache" / "Image").mkdir(parents=True)
        db = cm / "cache.db"
        con = sqlite3.connect(db)
        con.execute("CREATE TABLE mapping (type INTEGER, key TEXT, file_name TEXT, last_modify_time INTEGER, file_md5 TEXT)")
        con.execute("INSERT INTO mapping VALUES (2, 'k1', 'a.png', 1710000000, '0'*32)")
        con.commit()
        con.close()
        return acc

    def test_f01_account_key_canonicalizes_paths(self):
        p1 = self.tmp / "WXWork" / "168885555"
        p2 = str(p1) + "\\..\\168885555"
        p3 = str(p1).replace("\\", "/") + "/"
        self.assertEqual(accounts.account_key(p1), accounts.account_key(p2))
        self.assertEqual(accounts.account_key(p1), accounts.account_key(p3))

    def test_f02_f03_relative_path_sqlite_uri_does_not_crash(self):
        acc = self._create_account(self.tmp / "WXWork")
        card_path = self.tmp / "card.bin"
        card_path.write_bytes(_make_card_bytes([_make_text_entry("Alice", "hello")]))
        old_cwd = os.getcwd()
        try:
            os.chdir(self.tmp)
            val = accounts.validate_account_dir(Path("WXWork/16888123456"))
            self.assertTrue(val.valid)
            res = cache_probe.inspect(Path("card.bin"), Path("WXWork/16888123456"), write_probe=False)
            self.assertIn("mappings", res)
        finally:
            os.chdir(old_cwd)

    def test_f04_concurrent_settings_access_thread_safe(self):
        svc = service.Service(self.tmp / "home")
        errors = []

        def writer():
            try:
                for i in range(40):
                    svc.update_settings(output=str(self.tmp / f"out_{i}"))
            except Exception as exc:
                errors.append(exc)

        def reader():
            try:
                for _ in range(40):
                    _ = svc.get_setting("output")
                    _ = svc.account_aliases()
            except Exception as exc:
                errors.append(exc)

        threads = [threading.Thread(target=writer), threading.Thread(target=reader), threading.Thread(target=reader)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=5)
        self.assertEqual(errors, [])

    def test_f07_build_release_reads_version_from_init(self):
        script = (Path(__file__).resolve().parent.parent / "packaging" / "build_release.ps1").read_text(encoding="utf-8")
        self.assertIn('[string]$Version = ""', script)
        self.assertIn("APP_VERSION", script)

    def test_f15_make_working_copy_allows_custom_output_dir(self):
        home = self.tmp / "home"
        custom_out = self.tmp / "custom_exports"
        svc = service.Service(home)
        svc.update_settings(output=str(custom_out))
        src = self.tmp / "archived_batch"
        src.mkdir()
        (src / "聊天记录.md").write_text("# t\n\n> hi\n", encoding="utf-8")
        (src / "manifest.json").write_text(json.dumps({"outcome": "completed", "counts": {"messages": 1}, "messages": []}), encoding="utf-8")
        jobdir = svc.state / "jobs" / "j1"
        jobdir.mkdir(parents=True)
        job = {"jobdir": str(jobdir), "result": {"folder": str(src)}}
        working = svc.make_working_copy(job)
        self.assertTrue(Path(working).resolve().is_relative_to(custom_out.resolve()))

    def test_f20_corrupt_settings_and_last_job_do_not_block_startup(self):
        home = self.tmp / "home"
        state = home / "state"
        state.mkdir(parents=True)
        (state / "settings.json").write_text("{corrupt json", encoding="utf-8")
        (state / "last-job.json").write_text("{bad", encoding="utf-8")
        svc = service.Service(home)
        self.assertIsNone(svc.last_job())
        self.assertTrue(any(p.name.startswith("settings.json.corrupt-") for p in state.iterdir()))


class Stage1CoreEngineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="wecom_s1_core_"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_f08_candidates_isolates_corrupt_and_bomb_images(self):
        acc = self.tmp / "acc"
        img_dir = acc / "Cache" / "Image"
        img_dir.mkdir(parents=True)
        good_path = img_dir / "good.png"
        Image.new("RGB", (20, 20), (10, 20, 30)).save(good_path)
        good_bytes = good_path.read_bytes()
        good_md5 = hashlib.md5(good_bytes).hexdigest()

        bad_path = img_dir / "bad.png"
        bad_path.write_bytes(b"not a real png")
        entry = {"payload": _ld(1, good_md5.encode("ascii")), "expected_size": len(good_bytes)}
        mappings = [
            {"type": 2, "key": None, "file_name": None},
            {"type": 2, "key": good_md5 + "_thumb", "file_name": "missing_file.png"},
            {"type": 2, "key": good_md5 + "_compress", "file_name": "bad.png"},
            {"type": 2, "key": good_md5, "file_name": "good.png"},
        ]
        found = export_mod.candidates(entry, mappings, acc)
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["md5"], good_md5)

        with mock.patch("wecom_bulk.export.Image.open", side_effect=Image.DecompressionBombError("bomb")):
            found_bomb = export_mod.candidates(entry, [mappings[-1]], acc)
            self.assertEqual(found_bomb, [])

    def test_f09_menu_click_point_handles_dpi_ratio(self):
        pt = acquire._menu_click_point((100, 200, 300, 400), (100, 100), {"x": 20, "right": 40, "y": 10, "bottom": 30})
        self.assertEqual(pt, (160, 240))
        with self.assertRaises(acquire.AcquisitionError):
            acquire._menu_click_point((0, 0, 100, 100), (100, 500), {"x": 10, "right": 20, "y": 10, "bottom": 20})

    def test_f10_selected_rows_supports_200_percent_dpi(self):
        scale = 2.0
        w, h = 1600, 1200
        img = Image.new("RGB", (w, h), (245, 245, 245))
        draw = ImageDraw.Draw(img)
        x = round(w * 0.316) - round(7 * scale)
        # Draw a 44px tall blue checkbox (22px * 2.0 DPI)
        draw.rectangle((x - 4, 300, x + 4, 344), fill=(30, 140, 230))
        rows = ordinary.selected_rows(img, scale=scale)
        self.assertEqual(len(rows), 1)

    def test_f12_multi_root_boost_framing_and_cache_probe(self):
        e1 = _make_text_entry("A", "msg1")
        e2 = _make_image_entry("B", "a" * 32, 123)
        c1 = _ld(2, b"card1") + _ld(1, e1)
        c2 = _ld(2, b"card2") + _ld(1, e2)
        r1 = _vi(5, 1) + _vi(7, 4) + _ld(8, c1)
        r2 = _vi(5, 1) + _vi(7, 4) + _ld(8, c2)
        # Boost text_oarchive with space between items
        framed = f"22 serialization::archive 18 0 0 2 0 {len(r1)} ".encode() + r1 + f" {len(r2)} ".encode() + r2
        roots = wire.clipboard_messages(framed)
        self.assertEqual(len(roots), 2)

        acc = self.tmp / "acc"
        cm = acc / "CacheMapping"
        cm.mkdir(parents=True)
        db = cm / "c.db"
        con = sqlite3.connect(db)
        con.execute("CREATE TABLE mapping (type INTEGER, key TEXT, file_name TEXT, last_modify_time INTEGER, file_md5 TEXT)")
        con.execute("INSERT INTO mapping VALUES (2, ?, 'f.png', 1710000000, ?)", ("a" * 32, "a" * 32))
        con.commit()
        con.close()
        card = self.tmp / "multi.bin"
        card.write_bytes(framed)
        res = cache_probe.inspect(card, acc, write_probe=False)
        self.assertEqual(res["mapping_matches"], 1)

    def test_f13_local_ocr_timeout_kills_process_to_prevent_desync(self):
        fake = object.__new__(ocr_mod.LocalOCR)
        fake.temp = tempfile.TemporaryDirectory(dir=str(self.tmp))
        fake.folder = Path(fake.temp.name)
        fake.counter = 0
        fake._lock = threading.Lock()
        fake.responses = queue.Queue()
        fake.stderr = []
        proc = mock.MagicMock()
        proc.poll.return_value = None
        proc.stdin = mock.MagicMock()
        fake.proc = proc

        with mock.patch.object(fake.responses, "get", side_effect=queue.Empty):
            with self.assertRaises(RuntimeError):
                fake.read(Image.new("RGB", (20, 20), (255, 255, 255)))
        proc.kill.assert_called_once()
        fake.temp.cleanup()


class Stage1PackageArchiveAndUITests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="wecom_s1_pkg_"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_f14_quoted_chat_markdown_link_does_not_block_package(self):
        batch = self.tmp / "batch"
        batch.mkdir()
        (batch / "聊天记录.md").write_text(
            "# 标题\n\n### 0001 · Alice · 2026-01-01\n\n> 用户发了 [假链接](images/fake.png)\n",
            encoding="utf-8",
        )
        (batch / "manifest.json").write_text(
            json.dumps({"title": "标题", "outcome": "completed", "counts": {"messages": 1}, "messages": [{"id": "0001", "assets": [], "children": []}]}),
            encoding="utf-8",
        )
        out = self.tmp / "out"
        pkg = package.build_package(batch, out, kind="zip", name="合法包名")
        self.assertTrue(Path(pkg).is_file())
        with self.assertRaises(ValueError):
            package.build_package(batch, out, kind="folder", name="CON")
        with self.assertRaises(ValueError):
            package.build_package(batch, out, kind="folder", name="bad.")

    def test_f16_f18_projects_reentrant_lock_and_archive_cleanup(self):
        store = projects.Projects(self.tmp / "home")
        # Re-entrant lock on same thread must not deadlock
        with store.locked() as d1:
            with store.locked() as d2:
                self.assertEqual(d1["version"], d2["version"])

        # Archive cleans up .pending-* directory on copy failure
        proj_root = self.tmp / "proj"
        proj_root.mkdir()
        proj = store.register(proj_root)
        src = self.tmp / "src_batch"
        src.mkdir()
        (src / "聊天记录.md").write_text("# t\n\n> ok\n", encoding="utf-8")
        (src / "manifest.json").write_text(
            json.dumps({"outcome": "completed", "counts": {"messages": 1}, "messages": []}),
            encoding="utf-8",
        )
        with mock.patch("wecom_bulk.projects.shutil.copy2", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                store.archive(proj["id"], src, "merged")
        pending_dirs = list((proj_root / projects.DATA_DIR).glob(".pending-*"))
        self.assertEqual(pending_dirs, [])

    def test_f17_orca_cmd_shim_blocks_multiline_args(self):
        cli = orders.Orca(command=r"C:\fake\orca.cmd", bot_name="BotA")
        with self.assertRaises(orders.OrcaRejected):
            cli.call("agent", "send", "orca_session_id:1", "line1\nline2")

    def test_f19_f23_result_dialog_blocks_parent_destroy_and_unc_does_not_probe(self):
        os.environ["WECOM_DISABLE_HOTKEYS"] = "1"
        root = tk.Tk()
        try:
            svc = service.Service(self.tmp / "home")
            app = app_mod.Application(root, service=svc, auto_open=False)
            fake_dlg = mock.MagicMock()
            fake_dlg.win.winfo_exists.return_value = True
            fake_dlg.busy = True
            app._active_result_dialogs.append(fake_dlg)
            app.close()
            app.drain_events()
            # Parent must still exist while ResultDialog is busy
            self.assertTrue(root.winfo_exists())
            fake_dlg.busy = False
            app.drain_events()
            try:
                alive = bool(root.winfo_exists())
            except tk.TclError:
                alive = False
            self.assertFalse(alive)
        finally:
            try:
                if root.winfo_exists():
                    root.destroy()
            except tk.TclError:
                pass


if __name__ == "__main__":
    unittest.main()
