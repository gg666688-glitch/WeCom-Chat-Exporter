"""Proof export: one copied card + read-only plaintext media cache mapping.

No client automation, network requests, injected code, or encrypted DB access.
This is a separate feasibility implementation; the existing MVP is untouched.
"""
from __future__ import annotations
import argparse
from collections import Counter
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import time
from zoneinfo import ZoneInfo

from PIL import Image

from wecom_export.archive import Archive, Asset, Message, safe_name
from .control import Cancelled, check
from .cache_probe import inspect as inspect_cache, strings
from .paths import default_home
from .wire import clipboard_messages, fields


def one(values, number, default=None):
    matches = [field.value for field in values if field.number == number]
    if len(matches) > 1:
        raise ValueError(f"Unexpected repeated field {number}")
    return matches[0] if matches else default


def utf8(value):
    return value.decode("utf-8") if isinstance(value, bytes) else None


def parse(card: bytes):
    output = []
    titles = []
    outer_entries = 0
    def visit(container_data, prefix="", depth=0):
        if depth > 12:
            raise ValueError("Nested record depth exceeds validated safety limit")
        container = fields(container_data)
        local_index = 0
        for item in container:
            if item.number != 1 or not isinstance(item.value, bytes):
                continue
            row = fields(item.value)
            local_index += 1
            path = prefix + f"{local_index:04d}"
            timestamp = one(row, 2)
            sender = utf8(one(row, 11, b""))
            if not sender or not isinstance(timestamp, int) or not 946684800 < timestamp < 4102444800:
                raise ValueError("Record entry lacks a validated sender/timestamp shape")
            payloads = [field for field in row if field.number >= 100]
            if len(payloads) != 1:
                raise ValueError("Record entry payload is not uniquely identified")
            payload = payloads[0]
            if not isinstance(payload.value, bytes):
                raise ValueError("Record entry payload is not length-delimited bytes")
            decoded = {"index": len(output) + 1, "path": path, "parent_path": prefix.rstrip(".") or None,
                       "local_index": local_index, "sender": sender, "sender_id": one(row, 1),
                       "sender_org": utf8(one(row, 14, b"")), "sender_name_source": "native_clipboard_field_11_not_necessarily_visible_nickname",
                       "time_seconds": timestamp,
                       "time": datetime.fromtimestamp(timestamp, ZoneInfo("Asia/Taipei")).isoformat(),
                       "payload_field": payload.number, "text": "", "kind": "unknown", "payload": payload.value,
                       "source_entry_sha256": hashlib.sha256(item.value).hexdigest()}
            data = fields(payload.value)
            if payload.number == 101:
                fragments = []
                for element in data:
                    if element.number != 1 or not isinstance(element.value, bytes):
                        continue
                    element_fields = fields(element.value)
                    kind = one(element_fields, 1)
                    raw_content = one(element_fields, 2, b"")
                    content = fields(raw_content) if isinstance(raw_content, bytes) else []
                    if kind in (0, 3):
                        piece = utf8(one(content, 1, b""))
                        fragments.append(piece if piece is not None else "[不可解码文本]")
                    else:
                        fragments.append(f"[未解释的富文本元素 {kind}]")
                decoded.update(kind="text", text="".join(fragments))
            elif payload.number == 103:
                filename = utf8(one(data, 2, b""))
                decoded.update(kind="attachment" if filename else "image", filename=filename,
                               expected_size=one(data, 4), text=f"[附件：{filename}]" if filename else "[图片]")
            elif payload.number == 102:
                decoded.update(kind="video", expected_size=one(data, 3), text="[视频]")
            elif payload.number == 105 and isinstance(one(data, 107), bytes):
                link = fields(one(data, 107))
                title = utf8(one(link, 1, b"")) or ""
                url = utf8(one(link, 3, b"")) or ""
                decoded.update(kind="link", expected_size=one(link, 15), text=(title + "\n" + url).strip() or "[链接]")
            elif payload.number == 107:
                decoded.update(kind="nested", text=utf8(one(data, 2, b"")) or "[嵌套聊天记录]")
            output.append(decoded)
            if len(output) > 50000:
                raise ValueError("Too many record entries")
            if decoded["kind"] == "nested":
                visit(payload.value, path + ".", depth + 1)
    for root_index, message_data in enumerate(clipboard_messages(card)):
        root = fields(message_data)
        container_data = one(root, 8)
        if not isinstance(container_data, bytes):
            raise ValueError("Clipboard message does not contain a record container")
        container = fields(container_data)
        titles.append(utf8(one(container, 2, b"")))
        outer_entries += sum(field.number == 1 for field in container)
        visit(container_data, "" if root_index == 0 else f"card{root_index + 1}.")
    if not output:
        raise ValueError("No record entries found")
    return {"titles": titles, "outer_entries": outer_entries, "messages": output}


def candidates(entry, mappings, account, *, cancel=None, imports=()):
    refs = list(strings(entry["payload"]))
    hashes = {value.lower() for value in refs if re.fullmatch(r"[0-9a-fA-F]{32}", value)}
    cache_root = (account / "Cache").resolve()
    found = []
    for row in mappings:
        check(cancel)
        row_key = row.get("key")
        row_file = row.get("file_name")
        if not isinstance(row_key, str) or not isinstance(row_file, str) or not row_file:
            continue
        if not any(row_key == value or (len(value) == 300 and row_key.startswith(value))
                   or (len(value) == 32 and value.lower() in hashes and value in row_key) for value in refs):
            continue
        try:
            path = Path(row_file)
            if not path.is_absolute():
                folder = {1: "File", 2: "Image", 3: "Voice", 4: "Video"}.get(row.get("type"))
                if not folder:
                    continue
                path = account / "Cache" / folder / path
            path = path.resolve()
            if not path.is_relative_to(cache_root) or not path.is_file():
                continue
            md5, sha = hashlib.md5(), hashlib.sha256()
            total_bytes = 0
            with path.open("rb") as stream:
                while chunk := stream.read(1024 * 1024):
                    check(cancel)
                    md5.update(chunk)
                    sha.update(chunk)
                    total_bytes += len(chunk)
        except OSError:
            continue
        digest = md5.hexdigest()
        variant = "thumb" if row_key.endswith("_thumb") else ("compress" if row_key.endswith("_compress") else "exact")
        info = {"path": path, "type": row["type"], "variant": variant, "bytes": total_bytes,
                "md5_matches_copied_reference": digest in hashes, "md5": digest, "sha256": sha.hexdigest(), "pixels": 0}
        if path.suffix.lower() in (".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"):
            try:
                with Image.open(path) as image:
                    info["pixels"] = image.width * image.height
                    info["dimensions"] = list(image.size)
            except (OSError, ValueError, Image.DecompressionBombError):
                continue
        found.append(info)
    for source in imports:
        check(cancel)
        try:
            path = Path(source)
            if not path.is_file() or path.stat().st_size != entry.get("expected_size"):
                continue
            md5, sha = hashlib.md5(), hashlib.sha256()
            total_bytes = 0
            with path.open("rb") as stream:
                while chunk := stream.read(1024 * 1024):
                    check(cancel)
                    md5.update(chunk)
                    sha.update(chunk)
                    total_bytes += len(chunk)
        except OSError:
            continue
        digest = md5.hexdigest()
        if digest in hashes:
            info = {"path": path, "type": 0, "variant": "user_selected_original", "bytes": total_bytes,
                    "md5_matches_copied_reference": True, "md5": digest, "sha256": sha.hexdigest(), "pixels": 0}
            if path.suffix.lower() in (".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"):
                try:
                    with Image.open(path) as image:
                        info["pixels"] = image.width * image.height
                        info["dimensions"] = list(image.size)
                except (OSError, ValueError, Image.DecompressionBombError):
                    pass
            found.append(info)
    return found


def _open_archive(output, title, existing, digest):
    if existing is None:
        return Archive(output, title)
    old = json.loads((Path(existing) / "manifest.json").read_text(encoding="utf-8"))
    if old["source"].get("clipboard_sha256") != digest:
        raise ValueError("补全目标与原整卡校验值不同，未修改结果。")
    archive = Archive.__new__(Archive)
    archive.root, archive.title, archive.started = Path(existing), old["title"], old["started_at"]
    archive.messages, archive.issues = [], []
    archive.coverage, archive.cancelled = "unverified", False
    return archive


def _save(archive, selected, asset, mid, cancel):
    path = selected["path"]
    folder = "images" if asset.kind == "image" else "attachments"
    target = archive.root / folder / (safe_name(mid, limit=30) + "_" + selected["sha256"][:12] + "_" + safe_name(path.name, limit=60))
    temporary = target.with_name(target.name + "." + os.urandom(4).hex() + ".part")
    try:
        # Archived copies may legitimately omit empty asset directories.
        target.parent.mkdir(parents=True, exist_ok=True)
        valid_existing = False
        if target.is_file():
            with target.open("rb") as stream:
                valid_existing = hashlib.file_digest(stream, "sha256").hexdigest() == selected["sha256"]
        if not valid_existing:
            sha, md5 = hashlib.sha256(), hashlib.md5()
            with path.open("rb") as stream, temporary.open("xb") as destination:
                while chunk := stream.read(1024 * 1024):
                    check(cancel)
                    destination.write(chunk)
                    sha.update(chunk)
                    md5.update(chunk)
            if sha.hexdigest() != selected["sha256"] or md5.hexdigest() != selected["md5"]:
                raise OSError("原文件在读取期间发生变化，未计作成功")
            if target.exists():
                # Preserve an unexpectedly modified prior output instead of overwriting it.
                target = target.with_name(target.stem + "_" + str(time.time_ns()) + target.suffix)
            os.replace(temporary, target)
        asset.path = target.relative_to(archive.root).as_posix()
        asset.sha256, asset.status, asset.reason = selected["sha256"], "success", ""
    except Cancelled:
        raise
    except OSError as exc:
        asset.status, asset.reason = "failed", str(exc)
    finally:
        temporary.unlink(missing_ok=True)


def export(card: Path, account: Path, output: Path, *, cancel=None, progress=None, existing=None,
           imports=(), formal=False, acquisition=None):
    progress = progress or (lambda **kwargs: None)
    started = time.perf_counter()
    check(cancel)
    data = card.read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    parsed = parse(data)
    parsed_ms = (time.perf_counter() - started) * 1000
    progress(phase="cache", done=0, total=len(parsed["messages"]), label="整卡已读取，正在后台匹配资源")
    lookup = inspect_cache(card, account, cancel=cancel, write_probe=False)
    mapping = lookup["mappings"]
    check(cancel)
    archive = _open_archive(output, parsed["titles"][0] or "合并聊天记录", existing, digest)
    rows, resource_results, message_index = [], [], {}
    source = {"mode": "whole_card_clipboard_plus_plaintext_cache_mapping", "clipboard_sha256": digest,
              "schema_status": "verified_for_this_client_schema_not_an_official_public_contract",
              "client_version": "5.0.13.6012", "front_end_actions_after_copy": 0, "network_requests": 0,
              "source_outer_entries": parsed["outer_entries"], "source_entries": len(parsed["messages"]), "ocr_used": False,
              "parse_ms": round(parsed_ms, 3), "acquisition": acquisition or {"source": "saved_snapshot"}}
    terminal = None
    try:
        for entry in parsed["messages"]:
            check(cancel)
            mid = entry["path"]
            message = Message(mid, entry["sender"], entry["time"], entry["text"], kind=entry["kind"])
            message.warnings.append("发言人使用整卡结构中的身份名；可能与界面昵称不同，身份 ID 保存在结构化清单。")
            if entry["parent_path"]:
                message_index[entry["parent_path"]].children.append(message)
            else:
                archive.messages.append(message)
            message_index[mid] = message
            rows.append({key: value for key, value in entry.items() if key != "payload"})
            progress(phase="export", done=entry["index"] - 1, total=len(parsed["messages"]), label=f"导出 {entry['index']}/{len(parsed['messages'])}")
            if entry["kind"] in ("text", "nested"):
                continue
            if entry["kind"] == "unknown":
                message.kind = "unsupported"
                archive.issue("UNKNOWN_PAYLOAD", f"尚未验证的类型字段 {entry['payload_field']}；原始整卡保留在本机状态目录。", mid)
                continue
            files = candidates(entry, mapping, account, cancel=cancel, imports=imports)
            originals = [item for item in files if item["md5_matches_copied_reference"] and item["bytes"] == entry.get("expected_size")]
            if entry["kind"] == "video":
                originals = [item for item in originals if item["path"].suffix.lower() == ".mp4"]
            outcome, selected = "unavailable", None
            if originals:
                selected = originals[0]
                outcome = "link_preview_verified" if entry["kind"] == "link" else "original_md5_and_size_verified"
            elif entry["kind"] == "image":
                previews = [item for item in files if item["pixels"] > 0 and item["variant"] in ("thumb", "compress")]
                if previews:
                    selected = max(previews, key=lambda item: item["pixels"])
                    outcome = "cached_preview_only"
            # Some ordinary native images carry a filename in the file payload.
            # Classify for presentation only after decoding the actual matched file.
            decoded_image = entry['kind']=='attachment' and selected and selected.get('pixels',0)>0
            if decoded_image:
                message.kind='image'
                message.text=f"[图片：{entry.get('filename') or selected['path'].name}]"
                rows[-1].update(kind='image',source_kind='attachment',text=message.text)
            asset_kind = "image" if entry["kind"] in ("image", "link") or decoded_image else "attachment"
            if outcome == "cached_preview_only" or selected is None:
                reason = "仅取得客户端缓存预览，未取得与整卡原始资源校验值一致的原图" if selected else "未找到通过校验的原始文件"
                message.assets.append(Asset(asset_kind, "原始文件", reason=reason, provenance="bulk_clipboard_cache"))
                message.warnings.append(reason)
                archive.issue("ORIGINAL_UNAVAILABLE", reason, mid)
            if selected:
                label = entry.get("filename") or selected["path"].name
                if outcome == "cached_preview_only":
                    label = "缓存预览（非原图）·" + label
                if entry["kind"] == "link":
                    label = "链接卡片预览·" + label
                asset = Asset(asset_kind, label, provenance="user_selected_md5_size_verified" if selected["variant"] == "user_selected_original" else "plaintext_CacheMapping_" + outcome)
                message.assets.append(asset)
                _save(archive, selected, asset, mid, cancel)
                if asset.status != "success":
                    outcome = "copy_failed"
                    archive.issue("COPY_FAILED", asset.reason, mid)
            resource_results.append({"message_id": mid, "kind": entry["kind"], "outcome": outcome,
                                     "expected_bytes": entry.get("expected_size"), "matched_cache_candidates": len(files),
                                     "selected": {key: value for key, value in selected.items() if key != "path"} if selected else None})
            if existing is None and entry["index"] % 10 == 0:
                archive.finish(source, "running")
        archive.coverage = "all_copied_card_entries_decoded_in_serialized_order"
    except Cancelled:
        archive.cancelled = True
        terminal = "cancelled"
        archive.issue("CANCELLED", "已取消，已获取的部分内容保留。")
    except Exception as exc:
        terminal = "partial_error"
        archive.issue("EXPORT_ERROR", str(exc))
    if terminal is None:
        terminal = "completed_with_missing" if archive.issues else "completed"
    source["elapsed_seconds"] = round(time.perf_counter() - started, 3)
    if existing is not None and terminal in ("cancelled", "partial_error"):
        previous = json.loads((Path(existing) / "manifest.json").read_text(encoding="utf-8"))
        verification = json.loads((Path(existing) / "bulk_verification.json").read_text(encoding="utf-8"))
        resources = verification["resources"]
        return {"folder": str(existing), **source, "outcome": terminal, "counts": previous["counts"],
                "previous_result_retained": True, "resource_outcomes": verification["resource_outcomes"],
                "missing": [row for row in resources if row["outcome"] in ("cached_preview_only", "unavailable", "copy_failed")]}
    report = archive.finish(source, terminal if formal else "bulk_feasibility_proof_with_explicit_missing_originals")
    archive._write_json("structured_messages.json", rows)
    totals = dict(Counter(row["outcome"] for row in resource_results))
    archive._write_json("bulk_verification.json", {"source": source, "message_kinds": dict(Counter(row["kind"] for row in rows)),
                        "resource_outcomes": totals, "resources": resource_results})
    progress(phase="done", done=len(rows), total=len(parsed["messages"]), label="已写入导出清单")
    return {"folder": str(archive.root), **source, "outcome": terminal, "counts": report["counts"],
            "resource_outcomes": totals, "missing": [row for row in resource_results if row["outcome"] in ("cached_preview_only", "unavailable", "copy_failed")]}


def main():
    parser = argparse.ArgumentParser(description="整卡剪贴板批量路线验证，不操作客户端界面")
    parser.add_argument("card", type=Path)
    parser.add_argument("--account", type=Path, required=True)
    parser.add_argument("--out", type=Path, default=default_home() / "bulk-proofs")
    args = parser.parse_args()
    print(json.dumps(export(args.card, args.account, args.out), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
