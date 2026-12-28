import tempfile
from pathlib import Path
import unittest

from wecom_bulk.export import parse
from wecom_bulk.wire import clipboard_messages, fields, varint
from wecom_bulk.probe import schemas


def v(value):
    result = bytearray()
    while value > 127:
        result.append((value & 127) | 128)
        value >>= 7
    return bytes(result + bytes([value]))


def number(key, value):
    return v(key << 3) + v(value)


def blob(key, value):
    return v((key << 3) | 2) + v(len(value)) + value


def framed(data):
    return b"22 serialization::archive 19 0 0 1 0 " + str(len(data)).encode() + b" " + data + b"\n"


def row(body, sender="测试发言人", timestamp=1796305031):
    rich = blob(1, number(1, 0) + blob(2, blob(1, body.encode())))
    return number(1, 123) + number(2, timestamp) + blob(11, sender.encode()) + blob(101, rich)


class BulkTests(unittest.TestCase):
    def test_offscreen_order_and_repetitions_are_preserved_without_dedup(self):
        records = [row("相同正文"), row("相同正文"), row("末条\n第二行", timestamp=1796400076)]
        card = framed(blob(8, b"".join(blob(1, item) for item in records) + blob(2, "测试标题".encode())))
        result = parse(card)
        self.assertEqual([item["index"] for item in result["messages"]], [1, 2, 3])
        self.assertEqual([item["text"] for item in result["messages"]], ["相同正文", "相同正文", "末条\n第二行"])
        self.assertEqual(result["messages"][0]["time"], "2026-12-03T21:37:11+08:00")

    def test_private_format_length_is_enforced(self):
        with self.assertRaisesRegex(ValueError, "Truncated clipboard"):
            clipboard_messages(b"22 serialization::archive 19 0 0 1 0 100 abc")
        with self.assertRaisesRegex(ValueError, "trailer"):
            clipboard_messages(framed(b"a") + b"UNEXPECTED")

    def test_protobuf_truncation_and_overflow_are_rejected(self):
        with self.assertRaises(ValueError):
            fields(b"\x0a\x10abc")
        with self.assertRaises(ValueError):
            varint(b"\xff" * 10, 0)
        with self.assertRaises(ValueError):
            fields(b"\x00\x01")

    def test_single_text_copy_is_not_mistaken_for_record_card(self):
        with self.assertRaises(ValueError):
            parse(framed(blob(8, blob(1, number(1, 0) + blob(2, b"text")))))

    def test_image_named_attachment_is_an_attachment(self):
        file_payload = blob(2, b"drawing.png") + number(4, 1234)
        record = number(1, 123) + number(2, 1796305031) + blob(11, b"Sender") + blob(103, file_payload)
        result = parse(framed(blob(8, blob(1, record))))["messages"][0]
        self.assertEqual(result["kind"], "attachment")
        self.assertEqual(result["filename"], "drawing.png")

    def test_nested_record_retains_parent_order_and_real_duplicate_children(self):
        inner = blob(1, row("相同子消息")) + blob(1, row("相同子消息")) + blob(2, b"Inner")
        parent = number(1, 123) + number(2, 1796305031) + blob(11, b"Sender") + blob(107, inner)
        outer = blob(1, row("开头")) + blob(1, parent) + blob(1, row("结尾"))
        result = parse(framed(blob(8, outer)))
        self.assertEqual(result["outer_entries"], 3)
        self.assertEqual(len(result["messages"]), 5)
        self.assertEqual([item["path"] for item in result["messages"]], ["0001", "0002", "0002.0001", "0002.0002", "0003"])
        self.assertEqual(result["messages"][2]["parent_path"], "0002")
        self.assertEqual(result["messages"][2]["text"], result["messages"][3]["text"])

    def test_non_plaintext_database_is_not_opened(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            (folder / "CacheMapping").mkdir()
            (folder / "CacheMapping" / "opaque.db").write_bytes(b"not-sqlite\x00" * 10)
            result = schemas(folder, folder / "probe.json")
            self.assertFalse(result[0]["sqlite_plaintext_header"])
            self.assertNotIn("tables", result[0])


if __name__ == "__main__":
    unittest.main()
