"""Relate copied media references to the normal plaintext CacheMapping index."""
from __future__ import annotations
import argparse
from collections import Counter
from contextlib import closing
import hashlib
import json
from pathlib import Path
import re
import sqlite3
from urllib.parse import urlsplit

from .wire import clipboard_messages, fields, text
from .control import check


def strings(data, depth=0):
    if depth > 24:
        return
    try:
        values = fields(data)
    except ValueError:
        return
    for field in values:
        if isinstance(field.value, bytes):
            value = text(field.value)
            if value is not None and value:
                yield value
            else:
                yield from strings(field.value, depth + 1)


def inspect(card: Path, account: Path, baseline: Path | None = None, *, cancel=None, write_probe=True):
    check(cancel)
    raw_roots = clipboard_messages(card.read_bytes())
    entries = []
    for root_index, raw_root in enumerate(raw_roots):
        root = fields(raw_root)
        container_raw = next(
            (field.value for field in root if field.number == 8 and isinstance(field.value, bytes)),
            None,
        )
        if container_raw is None:
            continue
        container = fields(container_raw)
        prefix = "" if root_index == 0 else f"card{root_index + 1}."
        for field in container:
            if field.number == 1 and isinstance(field.value, bytes):
                entries.append((prefix, fields(field.value)))
    candidates = set()
    per_entry = []
    def visit(rows, prefix="", depth=0):
        if depth > 12:
            raise ValueError("Nested cache probe depth exceeds limit")
        for index, row in enumerate(rows, 1):
            payloads = [field for field in row if field.number >= 100 and field.number != 101]
            if not payloads:
                continue
            payload = payloads[0]
            if not isinstance(payload.value, bytes):
                continue
            if payload.number == 107:
                children = [
                    fields(field.value)
                    for field in fields(payload.value)
                    if field.number == 1 and isinstance(field.value, bytes)
                ]
                visit(children, prefix + str(index) + ".", depth + 1)
                continue
            values = list(strings(payload.value))
            candidates.update(values)
            per_entry.append({"index": prefix + str(index), "field": payload.number, "strings": values})
    by_prefix: dict[str, list] = {}
    for prefix, row in entries:
        by_prefix.setdefault(prefix, []).append(row)
    for prefix, group in by_prefix.items():
        visit(group, prefix=prefix)
    keys = set(candidates)
    for value in candidates:
        keys.add(hashlib.md5(value.encode("utf-8")).hexdigest())
        keys.add(hashlib.sha1(value.encode("utf-8")).hexdigest())
    mapping = [p for p in (account / "CacheMapping").glob("*.db") if p.is_file()]
    if len(mapping) != 1:
        valid = []
        for candidate in mapping:
            try:
                with candidate.open("rb") as stream:
                    if stream.read(16) != b"SQLite format 3\0":
                        continue
                with closing(sqlite3.connect(candidate.resolve().as_uri() + "?mode=ro", uri=True, timeout=1)) as conn:
                    conn.execute("PRAGMA query_only=ON")
                    if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='mapping'").fetchone():
                        valid.append(candidate)
            except Exception:
                continue
        if len(valid) == 1:
            mapping = valid
        else:
            raise RuntimeError("Expected exactly one mapping database")
    with mapping[0].open("rb") as stream:
        if stream.read(16) != b"SQLite format 3\0":
            raise RuntimeError("Mapping is not plaintext SQLite; not opened")
    found = []
    with closing(sqlite3.connect(mapping[0].resolve().as_uri() + "?mode=ro", uri=True, timeout=1)) as connection:
        connection.execute("PRAGMA query_only=ON")
        values = list(keys)
        for start in range(0, len(values), 200):
            check(cancel)
            chunk = values[start:start + 200]
            placeholders = ",".join("?" for _ in chunk)
            found.extend(dict(zip(("type", "key", "file_name", "last_modify_time", "file_md5"), row)) for row in connection.execute(
                f'SELECT type,key,file_name,last_modify_time,file_md5 FROM mapping WHERE key IN ({placeholders})', chunk))
        # Native image keys include a short cache-variant suffix after the copied file locator.
        for value in candidates:
            check(cancel)
            if len(value) != 300 and not re.fullmatch(r"[a-fA-F0-9]{32}", value):
                continue
            escaped = value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            pattern = escaped + "%" if len(value) == 300 else "%" + escaped + "%"
            found.extend(dict(zip(("type", "key", "file_name", "last_modify_time", "file_md5"), row)) for row in connection.execute(
                "SELECT type,key,file_name,last_modify_time,file_md5 FROM mapping WHERE key LIKE ? ESCAPE '\\'", (pattern,)))
        source_files = set()
        if baseline:
            old = json.loads((baseline / "manifest.json").read_text(encoding="utf-8"))
            source_files = {asset["label"] for message in old["messages"] for asset in message["assets"]}
            for name in source_files:
                escaped = name.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
                found.extend(dict(zip(("type", "key", "file_name", "last_modify_time", "file_md5"), row)) for row in connection.execute(
                    "SELECT type,key,file_name,last_modify_time,file_md5 FROM mapping WHERE file_name LIKE ? ESCAPE '\\'", ("%" + escaped,)))
        counts = list(connection.execute("SELECT type,COUNT(*) FROM mapping GROUP BY type"))
    unique = {(row["type"], row["key"]): row for row in found}
    if not write_probe:
        return {"mappings": list(unique.values()), "mapping_matches": len(unique)}
    result = {"clipboard_entries": len(entries), "media_entries": per_entry, "mapping_type_counts": counts,
              "matched_mappings": list(unique.values())}
    output = card.parent / "cache-mapping-probe.json"
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    def category(value):
        if value.startswith(("http://", "https://")):
            return "url:" + (urlsplit(value).hostname or "")
        if re.fullmatch(r"[a-fA-F0-9]{32}", value):
            return "hex32"
        if re.fullmatch(r"[a-fA-F0-9]{64}", value):
            return "hex64"
        return "other_string"
    return {"output": str(output), "clipboard_entries": len(entries), "media_entries": len(per_entry),
            "reference_types": dict(Counter(category(value) for value in candidates)),
            "mapping_matches": len(unique), "mapping_types": counts,
            "matched_file_suffixes": dict(Counter(Path(row["file_name"]).suffix for row in unique.values()))}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("card", type=Path)
    parser.add_argument("account", type=Path)
    parser.add_argument("--baseline", type=Path)
    args = parser.parse_args()
    print(json.dumps(inspect(args.card, args.account, args.baseline), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
