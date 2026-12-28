import threading
import unittest
from unittest.mock import patch

from wecom_export.native import Cancelled, ClipboardLease, RecordUI, header_rows


class SafetyTests(unittest.TestCase):
    def ui(self):
        ui = RecordUI.__new__(RecordUI)
        ui.cancelled = threading.Event()
        ui.hwnd, ui.rect = 123, (0, 0, 800, 600)
        return ui

    def test_cancel_precedes_any_window_input(self):
        ui = self.ui()
        ui.cancelled.set()
        with self.assertRaises(Cancelled):
            ui.guard()

    def test_focus_change_prevents_click(self):
        ui = self.ui()
        with patch("wecom_export.native.is_record", return_value=True), \
             patch("win32gui.IsIconic", return_value=False), \
             patch("win32gui.GetWindowRect", return_value=ui.rect), \
             patch("win32gui.GetForegroundWindow", return_value=456), \
             patch.object(ui, "menu", return_value=None), \
             patch("wecom_export.native.mouse.click") as click:
            with self.assertRaisesRegex(RuntimeError, "前台窗口改变"):
                ui.click(50, 50)
            click.assert_not_called()

    def test_window_move_prevents_click(self):
        ui = self.ui()
        with patch("wecom_export.native.is_record", return_value=True), \
             patch("win32gui.IsIconic", return_value=False), \
             patch("win32gui.GetWindowRect", return_value=(10, 0, 810, 600)), \
             patch("wecom_export.native.mouse.click") as click:
            with self.assertRaisesRegex(RuntimeError, "尺寸发生变化"):
                ui.click(50, 50)
            click.assert_not_called()

    def test_other_application_clipboard_is_not_read_as_message(self):
        lease = ClipboardLease.__new__(ClipboardLease)
        with patch("win32clipboard.GetClipboardSequenceNumber", return_value=200), \
             patch("win32clipboard.GetClipboardOwner", return_value=456), \
             patch("wecom_export.native.process_path", return_value=r"C:\Other.exe"), \
             patch("win32clipboard.OpenClipboard") as opened:
            with self.assertRaisesRegex(RuntimeError, "其他应用"):
                lease.read_changed(100)
            opened.assert_not_called()

    def test_user_clipboard_update_is_not_overwritten(self):
        lease = ClipboardLease.__new__(ClipboardLease)
        lease.last_sequence, lease.saved = 100, [(13, "previous")]
        with patch("win32clipboard.GetClipboardSequenceNumber", return_value=101), \
             patch("win32clipboard.EmptyClipboard") as empty:
            self.assertFalse(lease.restore())
            empty.assert_not_called()

    def test_split_sender_and_time_are_recombined(self):
        lines = [
            {"text": "甲 @ 微信", "x": 30, "y": 120, "right": 120, "bottom": 136},
            {"text": "12 / 3 下午 9:00:00", "x": 145, "y": 121, "right": 300, "bottom": 136},
            {"text": "正文", "x": 30, "y": 151, "right": 70, "bottom": 168},
        ]
        rows = header_rows(lines, 1000, 105, 900)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["sender"], "甲@微信")
        self.assertEqual(rows[0]["time"], "12/3下午9:00:00")


if __name__ == "__main__":
    unittest.main()
