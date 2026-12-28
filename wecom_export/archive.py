"""Deterministic local archive writer; independent of the UI adapter."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime
import hashlib
import json
from pathlib import Path
import re
import shutil
from urllib.parse import quote
import uuid


def safe_name(value: str, limit: int = 90) -> str:
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", value).strip(" .")
    if len(cleaned) > limit:
        suffix = Path(cleaned).suffix
        if suffix and len(suffix) <= 16 and len(suffix) < limit:
            stem = cleaned[:-len(suffix)].rstrip(" .")[: max(1, limit - len(suffix))]
            cleaned = stem + suffix
        else:
            cleaned = cleaned[:limit].rstrip(" .")
    if not cleaned or re.fullmatch(r"(?i)(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\..*)?", cleaned):
        cleaned = "record_" + cleaned
    return cleaned


@dataclass
class Asset:
    kind: str
    label: str
    status: str = "unavailable"
    path: str | None = None
    sha256: str | None = None
    reason: str = "尚未获取原文件"
    provenance: str = ""


@dataclass
class Message:
    id: str
    sender: str | None
    time: str | None
    text: str
    kind: str = "text"
    assets: list[Asset] = field(default_factory=list)
    children: list["Message"] = field(default_factory=list)
    evidence: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


class Archive:
    def __init__(self, base: Path, title: str):
        now = datetime.now().astimezone()
        self.root = base / f"{now:%Y%m%d-%H%M%S}_{safe_name(title)}_{uuid.uuid4().hex[:6]}"
        self.root.mkdir(parents=True, exist_ok=False)
        for name in ("images", "attachments", "screenshots", "evidence"):
            (self.root / name).mkdir()
        self.title = title
        self.started = now.isoformat()
        self.messages: list[Message] = []
        self.issues: list[dict] = []
        self.coverage = "unverified"
        self.cancelled = False

    def issue(self, code: str, detail: str, message_id: str | None = None):
        self.issues.append({"code": code, "detail": detail, "message_id": message_id})

    def save_asset(self, source: Path, asset: Asset, message_id: str):
        """Only explicitly provided native-save/clipboard paths, never client cache scans."""
        if not source.is_file() or source.stat().st_size == 0:
            asset.status, asset.reason = "failed", "原文件不存在或为空"
            return
        folder = "images" if asset.kind == "image" else "attachments"
        target = self.root / folder / f"{safe_name(message_id)}_{uuid.uuid4().hex[:6]}_{safe_name(source.name)}"
        try:
            shutil.copy2(source, target)
            with target.open("rb") as stream:
                digest = hashlib.file_digest(stream, "sha256").hexdigest()
            with source.open("rb") as stream:
                original_digest = hashlib.file_digest(stream, "sha256").hexdigest()
            if digest != original_digest:
                raise OSError("复制前后文件校验不一致")
            asset.path = target.relative_to(self.root).as_posix()
            asset.sha256, asset.status, asset.reason = digest, "success", ""
        except OSError as exc:
            asset.status, asset.reason = "failed", str(exc)

    def finish(self, source: dict, outcome: str):
        def walk(messages):
            for m in messages:
                yield m
                yield from walk(m.children)
        all_messages = list(walk(self.messages))
        assets = [a for m in all_messages for a in m.assets]
        report = {"schema_version": 1, "title": self.title, "started_at": self.started,
                  "finished_at": datetime.now().astimezone().isoformat(), "outcome": outcome,
                  "coverage": self.coverage, "cancelled": self.cancelled, "source": source,
                  "counts": {"messages": len(all_messages),
                             "messages_ocr_fallback": sum(m.kind == "ocr_fallback" for m in all_messages),
                             "messages_unavailable": sum(m.kind == "unsupported" for m in all_messages),
                             "assets_success": sum(a.status == "success" for a in assets),
                             "assets_failed": sum(a.status == "failed" for a in assets),
                             "assets_unavailable": sum(a.status == "unavailable" for a in assets)},
                  "issues": self.issues, "messages": [asdict(m) for m in self.messages]}
        self._write_json("manifest.json", report)
        lines = [f"# {self.title}", "", f"导出状态：{outcome}；覆盖验证：{self.coverage}", "",
                 "发言人、时间或原文件无法读取时会明确标记。截图仅作核对证据。", ""]
        def render(messages, depth=0):
            for m in messages:
                lines.extend([f"{'#' * min(6, 3 + depth)} {m.id} · {m.sender or '发言人未读取'} · {m.time or '时间未读取'}", ""])
                # Quote all source text to keep it distinct from archive metadata.
                lines.extend("> " + s for s in m.text.splitlines())
                lines.append("")
                for asset in m.assets:
                    label = asset.label.replace("[", "\\[").replace("]", "\\]")
                    if asset.status == "success" and asset.path:
                        prefix = "!" if asset.kind == "image" else ""
                        lines.extend([f"{prefix}[{label}]({quote(asset.path, safe='/')})", ""])
                    else:
                        lines.extend([f"- {label}：{asset.status}（{asset.reason}）", ""])
                for warning in m.warnings:
                    lines.extend([f"- 核对提示：{warning}", ""])
                visual_evidence = [value for value in m.evidence if value.endswith(".png")]
                if visual_evidence:
                    lines.extend(["核对：" + " · ".join(f"[{'消息头' if '/evidence/' in '/' + value else '页面截图'}]({quote(value, safe='/')})" for value in visual_evidence), ""])
                render(m.children, depth + 1)
        render(self.messages)
        lines.extend(["## 导出问题", ""])
        lines.extend(f"- {i['code']}：{i['detail']}" for i in self.issues)
        if not self.issues:
            lines.append("无已检测到的问题；不等于已经证明没有遗漏。")
        (self.root / "聊天记录.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
        return report

    def _write_json(self, name, value):
        path = self.root / name
        temp = path.with_suffix(path.suffix + ".tmp")
        temp.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
        temp.replace(path)


def overlap_merge(previous: list[str], page: list[str]) -> tuple[list[str], int]:
    """Merge overlapping viewport sequences, preserving repeated messages in a page.

    No overlap is not proof of adjacency; callers must record that uncertainty.
    """
    for overlap in range(min(len(previous), len(page)), 0, -1):
        if previous[-overlap:] == page[:overlap]:
            return previous + page[overlap:], overlap
    return previous + page, 0
