"""Verify an actual bulk proof archive against its captured source object."""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path

from .export import parse


def walk(messages):
    for message in messages:
        yield message
        yield from walk(message["children"])


def verify(card, folder, baseline=None):
    parsed = parse(card.read_bytes())
    report = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    records = json.loads((folder / "structured_messages.json").read_text(encoding="utf-8"))
    actual = list(walk(report["messages"]))
    expected = parsed["messages"]
    checks = {"source_entry_count_matches": len(actual) == len(expected) == len(records),
              "source_order_matches": [m["id"] for m in actual] == [e["path"] for e in expected],
              "source_text_matches": all(a["text"] == b["text"] for a, b in zip(actual, expected)),
              "source_sender_and_time_match": all((a["sender"], a["time"]) == (b["sender"], b["time"]) for a, b in zip(actual, expected)),
              "unique_structural_paths": len({row["id"] for row in actual}) == len(actual)}
    asset_checks = []
    for message in actual:
        for asset in message["assets"]:
            if asset["status"] != "success":
                continue
            path = folder / asset["path"]
            if not path.resolve().is_relative_to(folder.resolve()):
                raise ValueError("Escaped relative asset path")
            with path.open("rb") as stream:
                asset_checks.append(hashlib.file_digest(stream, "sha256").hexdigest() == asset["sha256"])
    checks["all_saved_files_hash_valid"] = all(asset_checks)
    result = {"source_outer_entries": parsed["outer_entries"], "source_total_entries": len(expected),
              "nested_cards": sum(row["kind"] == "nested" for row in expected),
              "nested_children": sum(row["parent_path"] is not None for row in expected),
              "saved_files_checked": len(asset_checks), "checks": checks,
              "kind_counts": dict(Counter(row["kind"] for row in expected)),
              "first_time": expected[0]["time"], "last_time": expected[-1]["time"]}
    if baseline:
        old = json.loads((baseline / "manifest.json").read_text(encoding="utf-8"))
        native = [row["text"] for row in old["messages"] if row["kind"] == "text"]
        bodies = [row["text"] for row in expected if row["kind"] == "text"]
        exact = sum(body in bodies for body in native)
        contained = sum(any(body in source for source in bodies) for body in native)
        result["legacy_native_text_comparison"] = {"legacy_entries": len(native), "exact_matches": exact,
                                                  "matches_including_reply_context": contained}
        checks["legacy_native_text_covered"] = contained == len(native)
    result["all_checks_passed"] = all(checks.values())
    (folder / "source_verification.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("card", type=Path)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--baseline", type=Path)
    args = parser.parse_args()
    print(json.dumps(verify(args.card, args.folder, args.baseline), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
