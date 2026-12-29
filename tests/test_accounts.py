"""Synthetic tests for WeCom account discovery, persistence, switching, edge cases, and UI dialog."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import sqlite3
import tempfile
import tkinter as tk
import unittest
from unittest.mock import patch

from wecom_bulk import app as app_mod
from wecom_bulk.account_ui import open_account_picker
from wecom_bulk.accounts import (
    mask_identifier,
    resolve_account,
    scan_accounts,
    validate_account_dir,
)
from wecom_bulk.service import Service


def _varint(value: int) -> bytes:
    out = bytearray()
    while value >= 0x80:
        out.append((value & 0x7F) | 0x80)
        value >>= 7
    out.append(value)
    return bytes(out)


def _pb_varint(field_no: int, value: int) -> bytes:
    return _varint((field_no << 3) | 0) + _varint(value)


def _pb_bytes(field_no: int, payload: bytes) -> bytes:
    return _varint((field_no << 3) | 2) + _varint(len(payload)) + payload


def _boost_card(root_payload: bytes) -> bytes:
    # Minimal Boost archive envelope matching wire.clipboard_messages()
    return b"22 serialization::archive 19 0 0 1 0 " + str(len(root_payload)).encode("ascii") + b" " + root_payload + b"\n"


def _make_card(*, own_id: int, field7: int = 4) -> bytes:
    msg = _pb_varint(5, own_id) + _pb_varint(7, field7)
    return _boost_card(msg)


def _create_synthetic_account(
    root: Path,
    folder_name: str,
    *,
    rows: list[tuple[int, str, str, int, str]] | None = None,
    has_cache: bool = True,
    has_data: bool = True,
    config_dict: dict | None = None,
    encrypted_only_db: bool = False,
    omit_mapping_dir: bool = False,
    extra_valid_db: bool = False,
) -> Path:
    acct = root / folder_name
    acct.mkdir(parents=True, exist_ok=True)
    if has_cache:
        (acct / "Cache").mkdir(exist_ok=True)
    if has_data:
        (acct / "Data").mkdir(exist_ok=True)
    if config_dict is not None:
        (acct / "Config.cfg").write_text(json.dumps({"config": config_dict}, ensure_ascii=False), encoding="utf-8")
    if omit_mapping_dir:
        return acct

    mapping = acct / "CacheMapping"
    mapping.mkdir(exist_ok=True)
    if encrypted_only_db:
        (mapping / "opaque.db").write_bytes(b"not-sqlite-encrypted-header" + b"\x00" * 64)
        return acct

    def write_db(db_file: Path):
        conn = sqlite3.connect(db_file)
        try:
            conn.execute(
                "CREATE TABLE mapping (type INTEGER, key TEXT, file_name TEXT, last_modify_time INTEGER, file_md5 TEXT)"
            )
            for item in rows or []:
                conn.execute("INSERT INTO mapping VALUES (?, ?, ?, ?, ?)", item)
            conn.commit()
        finally:
            conn.close()

    write_db(mapping / "a1b2c3d4e5f60718293a4b5c6d7e8f90.db")
    if extra_valid_db:
        write_db(mapping / "ffffffffffffffffffffffffffffffff.db")
    return acct


class WeComAccountDiscoveryTests(unittest.TestCase):
    def test_single_account_auto_discovery_filters_system_dirs_and_persists(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            base = Path(tmpdir)
            home = base / "home"
            wx = base / "WXWork"
            wx.mkdir()
            # System noise directories that must never be mistaken for accounts
            for noise in ("Default", "qtCef", "Profiles", "Global", "ShaderCache", "Dictionaries"):
                (wx / noise).mkdir()
            sole = _create_synthetic_account(
                wx,
                "1688851234567890",
                rows=[(1, "k1", "img.jpg", 1798000100, "d41d8cd98f00b204e9800998ecf8427e")],
                config_dict={"HasEverLoginKey": True, "LoginCompanyId": "1970324999123456"},
            )

            svc = Service(home)
            svc.settings["cache_root"] = str(wx)
            svc.save_settings()

            res = svc.resolve_ordinary_account(auto_bind=True)
            self.assertEqual(res.state, "auto_bound")
            self.assertIsNotNone(res.account)
            self.assertEqual(res.account.path, sole)
            self.assertEqual(svc.settings["ordinary_account"], str(sole))
            self.assertEqual(svc.settings["ordinary_account_meta"]["source"], "auto")

            # Restarting Service remembers the bound account without re-binding
            svc_restarted = Service(home)
            res2 = svc_restarted.resolve_ordinary_account(auto_bind=True)
            self.assertEqual(res2.state, "bound")
            self.assertEqual(res2.account.path, sole)
            self.assertTrue(res2.account.is_bound)
            self.assertTrue(res2.account.is_last_used)

    def test_multi_account_discovery_sorting_switching_and_alias_persistence(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            base = Path(tmpdir)
            home = base / "home"
            wx = base / "WXWork"
            acct_old = _create_synthetic_account(
                wx,
                "1688850000001111",
                rows=[(1, "k1", "a.jpg", 1790000000, "0" * 32)],
                config_dict={"HasEverLoginKey": True, "LoginCompanyId": "1970001111"},
            )
            acct_new = _create_synthetic_account(
                wx,
                "1688850000002222",
                rows=[
                    (1, "k1", "a.jpg", 1798500000, "1" * 32),
                    (1, "k2", "b.jpg", 1798500200, "2" * 32),
                ],
                config_dict={"HasEverLoginKey": True, "account_name": "测试主号", "corp_name": "示例科技"},
            )
            # Incomplete numeric folder without CacheMapping must not be usable
            _create_synthetic_account(wx, "1688850000003333", omit_mapping_dir=True)

            svc = Service(home)
            svc.settings["cache_root"] = str(wx)
            svc.save_settings()

            res = svc.resolve_ordinary_account(auto_bind=True)
            self.assertEqual(res.state, "multiple")
            self.assertIsNone(res.account)
            self.assertEqual(len(res.report.usable_accounts), 2)
            self.assertEqual(len(res.report.incomplete_accounts), 1)
            # Most recently active account appears first
            self.assertEqual(res.report.usable_accounts[0].path, acct_new)
            self.assertEqual(res.report.usable_accounts[0].display_title, "测试主号")
            self.assertEqual(res.report.usable_accounts[0].detected_corp, "示例科技")

            # Bind first account, then switch to second, set alias, and verify persistence
            bound1 = svc.bind_ordinary_account(acct_new, source="selected")
            self.assertEqual(bound1.path, acct_new)
            svc.set_account_alias(acct_old, "备用运营号")
            bound2 = svc.bind_ordinary_account(acct_old, source="selected")
            self.assertEqual(bound2.display_title, "备用运营号")

            # Verify other account data is untouched
            self.assertTrue((acct_new / "CacheMapping").is_dir())
            svc_restarted = Service(home)
            res_after = svc_restarted.resolve_ordinary_account(auto_bind=True)
            self.assertEqual(res_after.state, "bound")
            self.assertEqual(res_after.account.path, acct_old)
            self.assertEqual(res_after.account.display_title, "备用运营号")

    def test_invalidated_bound_account_and_rebind(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            base = Path(tmpdir)
            home = base / "home"
            wx = base / "WXWork"
            acct1 = _create_synthetic_account(
                wx,
                "1688851111222233",
                rows=[(1, "k1", "a.jpg", 1798100000, "a" * 32)],
                config_dict={"HasEverLoginKey": True},
            )
            acct2 = _create_synthetic_account(
                wx,
                "1688854444555566",
                rows=[(1, "k2", "b.jpg", 1798200000, "b" * 32)],
                config_dict={"HasEverLoginKey": True},
            )
            svc = Service(home)
            svc.settings["cache_root"] = str(wx)
            svc.bind_ordinary_account(acct1, source="selected")

            # Remove previously bound directory to simulate expiration/move
            shutil.rmtree(acct1)

            res = svc.resolve_ordinary_account(auto_bind=True)
            self.assertEqual(res.state, "invalid_bound")
            self.assertIn("失效", res.message)
            with self.assertRaises(ValueError) as ctx:
                svc.account_for(_make_card(own_id=0, field7=4))
            self.assertIn("失效", str(ctx.exception))

            # Rebind to acct2 recovers cleanly
            svc.bind_ordinary_account(acct2, source="selected")
            self.assertEqual(svc.account_for(_make_card(own_id=0, field7=4)), acct2)

    def test_manual_fallback_and_exception_scenarios(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            base = Path(tmpdir)
            home = base / "home"
            wx_missing = base / "DoesNotExist"
            svc = Service(home)
            svc.settings["cache_root"] = str(wx_missing)
            svc.save_settings()

            # 1. Root does not exist
            res_missing = svc.resolve_ordinary_account(auto_bind=True)
            self.assertEqual(res_missing.state, "none")
            self.assertIn("未找到", res_missing.message)

            # 2. Encrypted / non-plaintext db is rejected without opening
            enc_dir = _create_synthetic_account(base / "manual", "1688859999888877", encrypted_only_db=True)
            val_enc = validate_account_dir(enc_dir)
            self.assertFalse(val_enc.valid)
            self.assertEqual(val_enc.status, "incomplete")

            # 3. Conflicting multiple valid SQLite DBs rejected
            conflict_dir = _create_synthetic_account(base / "manual", "1688859999888866", extra_valid_db=True)
            val_conflict = validate_account_dir(conflict_dir)
            self.assertFalse(val_conflict.valid)
            self.assertIn("多个冲突", val_conflict.reason)

            # 4. Unconfirmed directory (non-numeric name or 0 rows) is marked needs_confirm and never auto-bound
            wx_uncertain = base / "WXWorkUncertain"
            uncertain = _create_synthetic_account(wx_uncertain, "custom_export_folder", rows=[])
            res_uncertain = resolve_account(wx_uncertain, auto_select_single=True)
            self.assertEqual(res_uncertain.state, "needs_confirm")
            self.assertEqual(res_uncertain.account.status, "needs_confirm")

            # 5. Manual bind of external valid directory succeeds
            bound_manual = svc.bind_ordinary_account(uncertain, source="manual")
            self.assertEqual(bound_manual.path, uncertain)
            self.assertEqual(svc.settings["ordinary_account"], str(uncertain))

            # 6. PermissionError handled gracefully with clear Chinese message
            with patch.object(Path, "iterdir", side_effect=PermissionError("denied")):
                val_perm = validate_account_dir(uncertain)
                self.assertFalse(val_perm.valid)
                self.assertEqual(val_perm.status, "permission_denied")
                self.assertIn("无权限", val_perm.reason)

                report_perm = scan_accounts(wx_uncertain)
                self.assertFalse(report_perm.root_accessible)
                self.assertIn("无权限", report_perm.error)

    def test_merged_and_ordinary_export_routing_preserved(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            base = Path(tmpdir)
            home = base / "home"
            wx = base / "WXWork"
            acct_a = _create_synthetic_account(
                wx,
                "1688851000000001",
                rows=[(1, "k1", "a.jpg", 1798000000, "a" * 32)],
                config_dict={"HasEverLoginKey": True},
            )
            acct_b = _create_synthetic_account(
                wx,
                "1688851000000002",
                rows=[(1, "k2", "b.jpg", 1798000050, "b" * 32)],
                config_dict={"HasEverLoginKey": True},
            )
            svc = Service(home)
            svc.settings["cache_root"] = str(wx)
            svc.bind_ordinary_account(acct_a, source="selected")

            # Ordinary card uses bound ordinary_account (acct_a)
            self.assertEqual(svc.account_for(_make_card(own_id=0, field7=4)), acct_a)
            # Merged card with explicit own_id uses its own account (acct_b), unaffected by ordinary_account
            self.assertEqual(svc.account_for(_make_card(own_id=1688851000000002, field7=4)), acct_b)

    def test_desktop_ui_account_picker_switch_refreshes_range_and_masks_logs(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            base = Path(tmpdir)
            home = base / "home"
            wx = base / "WXWork"
            raw_id_1 = "1688857777111122"
            raw_id_2 = "1688858888333344"
            acct1 = _create_synthetic_account(
                wx,
                raw_id_1,
                rows=[(1, "k1", "a.jpg", 1798100000, "1" * 32)],
                config_dict={"HasEverLoginKey": True},
            )
            acct2 = _create_synthetic_account(
                wx,
                raw_id_2,
                rows=[(1, "k2", "b.jpg", 1798200000, "2" * 32)],
                config_dict={"HasEverLoginKey": True},
            )

            svc = Service(home)
            svc.settings["cache_root"] = str(wx)
            svc.bind_ordinary_account(acct1, source="selected")

            with patch.dict(os.environ, {"WECOM_EXPORTER_HOME": str(home), "WECOM_DISABLE_HOTKEYS": "1"}):
                root = tk.Tk()
                try:
                    application = app_mod.Application(root, service=svc, auto_open=False)
                    # Simulate an active range selection and an existing export job
                    application.range_state = {"hwnd": 12345, "at": 1.0}
                    existing_job = {"jobdir": str(home / "state" / "jobs" / "keep-me"), "result": None}
                    application.job = existing_job
                    root.update()

                    self.assertIn("已绑定", application.ord_badge_lbl.cget("text"))
                    self.assertEqual(application.ord_account_button.cget("text"), "切换账号")

                    # Open in-app picker, select acct2, and confirm switch
                    picker = open_account_picker(
                        application,
                        initial_resolution=application.account_resolution,
                        on_bound=application._on_ordinary_account_bound,
                    )
                    root.update()
                    self.assertEqual(len(picker._cards), 2)
                    picker.selected_path = str(acct2)
                    picker._sync_selection_visuals()
                    picker._confirm_selected()
                    root.update()

                    # Verify switch updated settings, cleared stale range_state, kept existing job
                    self.assertEqual(svc.settings["ordinary_account"], str(acct2))
                    self.assertIsNone(application.range_state)
                    self.assertIs(application.job, existing_job)
                    self.assertIn(mask_identifier(raw_id_2), application.ord_account_var.get())

                    # Verify operation.log does NOT contain raw account IDs or full account directory paths
                    log_text = (svc.state / "operation.log").read_text(encoding="utf-8")
                    self.assertNotIn(raw_id_1, log_text)
                    self.assertNotIn(raw_id_2, log_text)
                    self.assertNotIn(str(acct1), log_text)
                    self.assertNotIn(str(acct2), log_text)
                finally:
                    root.destroy()

    def test_roundtrip_switch_a_b_a_invalid_rejected_and_restart_restores(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            base = Path(tmpdir)
            home = base / "home"
            wx = base / "WXWork"
            acct_a = _create_synthetic_account(
                wx,
                "1688851000001001",
                rows=[(1, "ka", "a.jpg", 1798000100, "a" * 32)],
                config_dict={"HasEverLoginKey": True},
            )
            acct_b = _create_synthetic_account(
                wx,
                "1688852000002002",
                rows=[(1, "kb", "b.jpg", 1798000200, "b" * 32)],
                config_dict={"HasEverLoginKey": True},
            )
            invalid_dir = base / "not_an_account"
            invalid_dir.mkdir()

            svc = Service(home)
            svc.settings["cache_root"] = str(wx)
            svc.bind_ordinary_account(acct_a, source="selected")

            # Invalid directory must never overwrite an existing valid binding
            with self.assertRaises(ValueError):
                svc.bind_ordinary_account(invalid_dir, source="manual")
            self.assertEqual(svc.settings["ordinary_account"], str(acct_a))

            with patch.dict(os.environ, {"WECOM_EXPORTER_HOME": str(home), "WECOM_DISABLE_HOTKEYS": "1"}):
                root = tk.Tk()
                try:
                    application = app_mod.Application(root, service=svc, auto_open=False)
                    history_job = {
                        "jobdir": str(home / "state" / "jobs" / "hist-1"),
                        "result": {
                            "folder": str(home),
                            "outcome": "completed",
                            "counts": {"messages": 5, "messages_unavailable": 0},
                            "resource_outcomes": {"original_md5_and_size_verified": 2},
                            "missing": [],
                        },
                    }
                    application.job = history_job

                    # A -> B
                    application.range_state = {"hwnd": 101, "at": 1.0}
                    bound_b = svc.bind_ordinary_account(acct_b, source="selected")
                    application._on_ordinary_account_bound(bound_b)
                    self.assertEqual(svc.settings["ordinary_account"], str(acct_b))
                    self.assertIsNone(application.range_state)
                    self.assertIs(application.job, history_job)

                    # B -> A
                    application.range_state = {"hwnd": 202, "at": 2.0}
                    bound_a = svc.bind_ordinary_account(acct_a, source="selected")
                    application._on_ordinary_account_bound(bound_a)
                    self.assertEqual(svc.settings["ordinary_account"], str(acct_a))
                    self.assertIsNone(application.range_state)
                    self.assertIs(application.job, history_job)
                finally:
                    root.destroy()

            # Restart restores A cleanly
            restarted = Service(home)
            res = restarted.resolve_ordinary_account(auto_bind=True)
            self.assertEqual(res.state, "bound")
            self.assertEqual(res.account.path, acct_a)

    def test_needs_confirm_empty_cache_never_auto_binds(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            base = Path(tmpdir)
            home = base / "home"
            wx = base / "WXWork"
            # Numeric folder with valid CacheMapping schema but 0 rows and no plaintext name
            _create_synthetic_account(wx, "1688853000003003", rows=[], config_dict={"HasEverLoginKey": True})
            svc = Service(home)
            svc.settings["cache_root"] = str(wx)
            svc.save_settings()

            res = svc.resolve_ordinary_account(auto_bind=True)
            self.assertEqual(res.state, "needs_confirm")
            self.assertFalse(svc.settings.get("ordinary_account"))

    def test_multi_account_background_scan_does_not_block_main_ui(self):
        import time as _time

        with tempfile.TemporaryDirectory() as tmpdir:
            base = Path(tmpdir)
            home = base / "home"
            wx = base / "WXWork"
            for idx in range(6):
                _create_synthetic_account(
                    wx,
                    f"168885900000000{idx}",
                    rows=[(1, f"k{idx}", "a.jpg", 1798000000 + idx, f"{idx:032x}")],
                    config_dict={"HasEverLoginKey": True},
                )
            svc = Service(home)
            svc.settings["cache_root"] = str(wx)
            svc.save_settings()

            real_resolve = svc.resolve_ordinary_account

            def slow_resolve(*args, **kwargs):
                _time.sleep(0.25)
                return real_resolve(*args, **kwargs)

            with patch.dict(os.environ, {"WECOM_EXPORTER_HOME": str(home), "WECOM_DISABLE_HOTKEYS": "1"}):
                with patch.object(svc, "resolve_ordinary_account", side_effect=slow_resolve):
                    root = tk.Tk()
                    try:
                        t0 = _time.monotonic()
                        application = app_mod.Application(root, service=svc, auto_open=False)
                        elapsed = _time.monotonic() - t0
                        # Main window construction returns immediately without waiting for slow scan
                        self.assertLess(elapsed, 0.22)
                        self.assertIsNone(application.account_resolution)

                        # Wait for background scan to finish and drain UI event queue
                        deadline = _time.monotonic() + 2.0
                        while application.account_resolution is None and _time.monotonic() < deadline:
                            application.drain_events()
                            root.update()
                            _time.sleep(0.02)

                        self.assertIsNotNone(application.account_resolution)
                        self.assertEqual(application.account_resolution.state, "multiple")
                        self.assertEqual(len(application.account_resolution.report.usable_accounts), 6)
                        self.assertIn("6 个账号", application.ord_badge_lbl.cget("text"))
                    finally:
                        root.destroy()


if __name__ == "__main__":
    unittest.main()
