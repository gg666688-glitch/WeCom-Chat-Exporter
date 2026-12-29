"""Regression tests for Stage 2 (P2) fixes."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile
import time
import tkinter as tk
import unittest
from unittest import mock

from wecom_bulk import export as export_mod, package, projects, service, ui
from wecom_export.archive import Archive, Asset


class Stage2P2Tests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="wecom_s2_"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_f25_recovered_uncertain_notification_reaches_processed_with_valid_receipt(self):
        store = projects.Projects(self.tmp / "home", orca_bot_name="Bot")
        proj_root = self.tmp / "proj"
        proj_root.mkdir()
        proj = store.register(proj_root)

        batch_dir = self.tmp / "src_batch"
        batch_dir.mkdir()
        (batch_dir / "聊天记录.md").write_text("# t\n\n> msg\n", encoding="utf-8")
        (batch_dir / "manifest.json").write_text(
            json.dumps({"outcome": "completed", "counts": {"messages": 1}, "messages": []}),
            encoding="utf-8",
        )
        batch = store.archive(proj["id"], batch_dir, "merged")

        class FakeCLI:
            def __init__(self):
                self.sent_body = None

            def owner(self):
                return {"bot_id": "b1", "bot_name": "Bot", "session_id": "s1"}

            def call(self, *args):
                if args[:2] == ("agent", "show"):
                    return {"ok": True}
                if args[:2] == ("agent", "send"):
                    self.sent_body = args[3]
                    raise RuntimeError("network timeout")
                if args[:2] == ("agent", "read"):
                    return {"orcaSessionId": "s1", "entries": [{"role": "user", "text": self.sent_body}]}
                if args[:3] == ("bot", "item", "list"):
                    return {"items": []}
                return {}

        cli = FakeCLI()
        with self.assertRaises(RuntimeError):
            store.send(proj["id"], [batch["id"]], cli=cli)

        # Write valid token-matched processing receipt
        p_mid = store.get(proj["id"])
        notif = p_mid["notifications"][0]
        Path(notif["receipt_file"]).write_text(
            json.dumps(
                {
                    "project_id": proj["id"],
                    "notification_id": notif["id"],
                    "batch_ids": notif["batch_ids"],
                    "token": notif["token"],
                    "status": "processed",
                }
            ),
            encoding="utf-8",
        )
        reconciled = store.reconcile(proj["id"], cli=cli)
        self.assertEqual(reconciled["notifications"][0]["status"], "processed")
        self.assertEqual(reconciled["batches"][0]["delivery"], "processed")

    def test_f26_center_window_respects_secondary_negative_monitor(self):
        root = tk.Tk()
        root.withdraw()
        win = tk.Toplevel(root)
        try:
            with mock.patch("wecom_bulk.ui.monitor_work_area", return_value=(-1920, 0, 0, 1080)):
                ui.center_window(win, None, width=600, height=400)
                win.update_idletasks()
                self.assertLess(win.winfo_x(), 0)
        finally:
            win.destroy()
            root.destroy()

    def test_f28_prune_state_keeps_active_and_referenced_originals(self):
        svc = service.Service(self.tmp / "home")
        jobs_dir = svc.state / "jobs"
        orig_dir = svc.state / "originals"
        jobs_dir.mkdir(parents=True, exist_ok=True)
        orig_dir.mkdir(parents=True, exist_ok=True)

        kept_orig = orig_dir / "keep.png"
        kept_orig.write_bytes(b"123")
        old_orig = orig_dir / "old.png"
        old_orig.write_bytes(b"456")
        os.utime(old_orig, (time.time() - 5000, time.time() - 5000))

        # Create 5 jobs, oldest one is active last-job
        active_dir = jobs_dir / "j0"
        active_dir.mkdir()
        (active_dir / "job.json").write_text(json.dumps({"imports": [str(kept_orig)]}), encoding="utf-8")
        os.utime(active_dir, (time.time() - 10000, time.time() - 10000))
        (svc.state / "last-job.json").write_text(json.dumps({"jobdir": str(active_dir)}), encoding="utf-8")

        for i in range(1, 5):
            d = jobs_dir / f"j{i}"
            d.mkdir()
            (d / "job.json").write_text(json.dumps({"imports": []}), encoding="utf-8")
            os.utime(d, (time.time() - (5 - i) * 100, time.time() - (5 - i) * 100))

        svc.prune_state(keep_jobs=2, keep_originals=1)
        self.assertTrue(active_dir.exists())
        self.assertTrue((jobs_dir / "j4").exists())
        self.assertTrue((jobs_dir / "j3").exists())
        self.assertFalse((jobs_dir / "j1").exists())
        self.assertTrue(kept_orig.exists())

    def test_f29_save_succeeds_even_with_stale_part_file(self):
        arch = Archive(self.tmp / "out", "t")
        src = self.tmp / "pic.png"
        src.write_bytes(b"hello-bytes")
        sha = hashlib.sha256(b"hello-bytes").hexdigest()
        md5 = hashlib.md5(b"hello-bytes").hexdigest()
        asset = Asset("image", "pic.png")
        stale = arch.root / "images" / (f"0001_{sha[:12]}_pic.png.part")
        stale.write_bytes(b"stale")
        export_mod._save(arch, {"path": src, "sha256": sha, "md5": md5}, asset, "0001", None)
        self.assertEqual(asset.status, "success")

    def test_f30_reveal_result_passes_single_select_arg_for_comma_path(self):
        f = self.tmp / "a,b.zip"
        f.write_bytes(b"PK")
        with mock.patch("subprocess.Popen") as popen:
            package.reveal_result(f)
            args = popen.call_args[0][0]
            self.assertEqual(args, ["explorer.exe", f"/select,{f.resolve()}"])

    def test_f31_dev_cmd_and_iss_fixed(self):
        root = Path(__file__).resolve().parent.parent
        cmd_text = (root / "启动开发版.cmd").read_text(encoding="utf-8")
        self.assertIn("-m wecom_bulk %*", cmd_text)
        iss_text = (root / "packaging" / "WeComDesk.iss").read_text(encoding="utf-8")
        self.assertNotIn('Source: "{#DistDir}\\{#MyAppExeName}"', iss_text)


if __name__ == "__main__":
    unittest.main()
