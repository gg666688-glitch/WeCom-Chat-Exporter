import unittest
from unittest.mock import patch

from wecom_bulk.acquire import AcquisitionError, ClipboardBackup, Freshness, read_card


class ReleaseGuards(unittest.TestCase):
    def test_startup_clipboard_is_never_accepted_as_fresh(self):
        tracker = Freshness(100, clock=lambda: 0)
        with self.assertRaises(AcquisitionError):
            tracker.require(100)

    def test_expired_copy_is_rejected(self):
        clock = [0]
        tracker = Freshness(100, clock=lambda: clock[0])
        tracker.observe(101)
        clock[0] = 121
        with self.assertRaises(AcquisitionError):
            tracker.require(101)

    def test_consumed_copy_needs_a_real_new_sequence(self):
        tracker = Freshness(100, clock=lambda: 0)
        tracker.require(101)
        tracker.consume(101)
        with self.assertRaises(AcquisitionError):
            tracker.require(101)
        tracker.require(102)

    def test_copy_changed_during_dispatch_is_not_read(self):
        with patch("win32clipboard.OpenClipboard"), patch("win32clipboard.CloseClipboard"), \
             patch("win32clipboard.GetClipboardSequenceNumber", return_value=102), \
             patch("win32clipboard.GetClipboardData") as read:
            with self.assertRaises(AcquisitionError):
                read_card(101)
            read.assert_not_called()

    def test_clipboard_changed_after_lock_is_not_overwritten(self):
        backup = ClipboardBackup.__new__(ClipboardBackup)
        backup.last_sequence, backup.saved = 100, [(13, "previous")]
        with patch("win32clipboard.GetClipboardSequenceNumber", side_effect=[100, 101]), \
             patch("win32clipboard.OpenClipboard"), patch("win32clipboard.CloseClipboard"), \
             patch("win32clipboard.EmptyClipboard") as clear:
            self.assertFalse(backup.restore())
            clear.assert_not_called()


if __name__ == "__main__":
    unittest.main()
