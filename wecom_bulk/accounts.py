"""Safe, read-only WeCom local account discovery, validation, and masked display."""
from __future__ import annotations

from contextlib import closing
from dataclasses import dataclass, field
from datetime import datetime
import hashlib
import json
from pathlib import Path
import sqlite3
from typing import Any


# Known non-account system/Chromium subdirectories under WXWork.
NON_ACCOUNT_DIRS = frozenset({
    "default",
    "dictionaries",
    "global",
    "graphitedawncache",
    "grshadercache",
    "profiles",
    "qtcef",
    "safe browsing",
    "screen_ai",
    "segmentation_platform",
    "shadercache",
    "crashpad",
    "logs",
    "temp",
    "tmp",
})

# Plaintext keys that may safely carry a human-readable account/corp label if present in Config.cfg.
_NAME_KEYS = ("account_name", "user_name", "display_name", "real_name", "nick_name", "username", "nickname")
_CORP_NAME_KEYS = ("corp_name", "company_name", "corp_short_name", "org_name")


def mask_identifier(value: str | None) -> str:
    """Mask an account or corp identifier so raw sensitive IDs never leak to UI or logs."""
    raw = str(value or "").strip()
    if not raw:
        return "未知标识"
    if len(raw) <= 4:
        return raw[0] + "*" * max(1, len(raw) - 1)
    if len(raw) <= 8:
        return raw[:2] + "****" + raw[-2:]
    return raw[:4] + "****" + raw[-4:]


def account_key(path: Path | str) -> str:
    """Stable non-sensitive key for storing local user aliases in settings.json."""
    try:
        resolved = Path(path).resolve(strict=False)
    except OSError:
        resolved = Path(path)
    normalized = str(resolved).strip().lower()
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:16]


def brief_path_label(path: Path | str) -> str:
    """Return a short, privacy-safe directory hint (e.g. 'WXWork / 1688****7351')."""
    p = Path(path)
    leaf = mask_identifier(p.name) if p.name.isdigit() and len(p.name) >= 6 else (p.name or str(p))
    parent_name = p.parent.name if p.parent and p.parent.name else ""
    if parent_name:
        return f"{parent_name} / {leaf}"
    return leaf


def format_timestamp(ts: int | float | None) -> str:
    """Format a Unix timestamp into a concise local time string."""
    if not ts or ts <= 0:
        return "暂无缓存时间"
    try:
        dt = datetime.fromtimestamp(float(ts))
        return dt.strftime("%Y-%m-%d %H:%M")
    except (OSError, OverflowError, ValueError):
        return "暂无缓存时间"


@dataclass(frozen=True)
class AccountValidation:
    """Result of validating a single candidate WeCom account directory."""

    valid: bool
    status: str  # "verified", "needs_confirm", "missing", "permission_denied", "incomplete"
    reason: str
    mapping_db_count: int = 0
    mapping_rows: int = 0
    last_active_ts: int | None = None
    has_cache_dir: bool = False
    has_data_dir: bool = False
    has_config_login: bool = False
    is_numeric_id: bool = False
    detected_name: str = ""
    detected_corp: str = ""
    corp_id_masked: str = ""


@dataclass
class DiscoveredAccount:
    """Normalized representation of a discovered or bound WeCom local account."""

    path: Path
    key: str
    raw_id: str
    masked_id: str
    brief_dir: str
    status: str  # "verified", "needs_confirm", "incomplete", "permission_denied", "missing"
    usable: bool
    reason: str
    detected_name: str = ""
    detected_corp: str = ""
    corp_id_masked: str = ""
    alias: str = ""
    mapping_rows: int = 0
    last_active_ts: int | None = None
    has_cache_dir: bool = False
    has_data_dir: bool = False
    has_config_login: bool = False
    is_bound: bool = False
    is_last_used: bool = False

    @property
    def display_title(self) -> str:
        if self.alias:
            return self.alias
        if self.detected_name:
            return self.detected_name
        if self.raw_id.isdigit() and len(self.raw_id) >= 6:
            return f"企微账号 {self.masked_id}"
        return f"待确认账号 ({self.brief_dir})"

    @property
    def identity_confirmed(self) -> bool:
        return bool(self.alias or self.detected_name)

    @property
    def subtitle_parts(self) -> list[str]:
        parts: list[str] = []
        if self.raw_id.isdigit() and len(self.raw_id) >= 6:
            parts.append(f"标识 {self.masked_id}")
        if self.detected_corp:
            parts.append(f"企业 {self.detected_corp}")
        elif self.corp_id_masked:
            parts.append(f"企业标识 {self.corp_id_masked}")
        parts.append(f"目录 {self.brief_dir}")
        return parts

    @property
    def activity_summary(self) -> str:
        if not self.usable:
            return self.reason
        if self.mapping_rows > 0:
            return f"缓存索引 {self.mapping_rows:,} 条 · 最近活跃 {format_timestamp(self.last_active_ts)}"
        return "缓存索引为空（尚无聊天媒体记录，请确认是否为当前使用账号）"


@dataclass
class ScanReport:
    """Complete scan result of a WXWork cache root."""

    root: Path
    root_exists: bool
    root_accessible: bool
    error: str = ""
    accounts: list[DiscoveredAccount] = field(default_factory=list)
    incomplete_accounts: list[DiscoveredAccount] = field(default_factory=list)

    @property
    def usable_accounts(self) -> list[DiscoveredAccount]:
        return [a for a in self.accounts if a.usable]


def _read_plaintext_config(account_dir: Path) -> dict[str, Any]:
    """Read optional plaintext JSON Config.cfg without touching encrypted or binary files."""
    cfg_path = account_dir / "Config.cfg"
    try:
        if not cfg_path.is_file():
            return {}
        if cfg_path.stat().st_size > 2 * 1024 * 1024:
            return {}
        raw = cfg_path.read_bytes()
        if not raw.lstrip().startswith(b"{"):
            return {}
        parsed = json.loads(raw.decode("utf-8", errors="strict"))
        if not isinstance(parsed, dict):
            return {}
        inner = parsed.get("config", parsed)
        return inner if isinstance(inner, dict) else {}
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return {}


def _extract_plaintext_meta(cfg: dict[str, Any]) -> tuple[bool, str, str, str]:
    """Extract only verifiable plaintext metadata from Config.cfg."""
    has_login = bool(cfg.get("HasEverLoginKey")) or bool(cfg.get("LoginCompanyId"))
    detected_name = ""
    for key in _NAME_KEYS:
        val = cfg.get(key)
        if isinstance(val, str) and val.strip():
            detected_name = val.strip()[:48]
            break
    detected_corp = ""
    for key in _CORP_NAME_KEYS:
        val = cfg.get(key)
        if isinstance(val, str) and val.strip():
            detected_corp = val.strip()[:48]
            break
    corp_id_raw = cfg.get("LoginCompanyId")
    corp_id_masked = ""
    if isinstance(corp_id_raw, (int, str)) and str(corp_id_raw).strip() not in ("", "0"):
        corp_id_masked = mask_identifier(str(corp_id_raw).strip())
    return has_login, detected_name, detected_corp, corp_id_masked


def _inspect_cache_mapping(mapping_dir: Path) -> tuple[int, int, int | None, str]:
    """Inspect plaintext CacheMapping SQLite database strictly read-only.

    Returns (valid_db_count, row_count, max_last_modify_time, error_reason).
    Never opens encrypted or non-SQLite files.
    """
    try:
        candidates = [p for p in mapping_dir.glob("*.db") if p.is_file()]
    except PermissionError:
        return 0, 0, None, "无权限读取账号的 CacheMapping 目录。"
    except OSError:
        return 0, 0, None, "无法访问 CacheMapping 目录，请检查目录状态后重试。"

    if not candidates:
        return 0, 0, None, "账号目录缺少有效的缓存索引文件（CacheMapping/*.db）。"

    valid_dbs: list[tuple[int, int | None]] = []
    saw_permission_error = False
    for db_path in candidates:
        try:
            with db_path.open("rb") as stream:
                if stream.read(16) != b"SQLite format 3\0":
                    continue
            with closing(sqlite3.connect(db_path.resolve().as_uri() + "?mode=ro", uri=True, timeout=1)) as conn:
                conn.execute("PRAGMA query_only=ON")
                has_table = conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='mapping'"
                ).fetchone()
                if not has_table:
                    continue
                row = conn.execute("SELECT COUNT(*), MAX(last_modify_time) FROM mapping").fetchone()
                count = int(row[0] or 0) if row else 0
                max_ts = int(row[1]) if row and row[1] is not None else None
                valid_dbs.append((count, max_ts))
        except PermissionError:
            saw_permission_error = True
        except (OSError, sqlite3.Error, ValueError):
            continue

    if len(valid_dbs) == 1:
        return 1, valid_dbs[0][0], valid_dbs[0][1], ""
    if len(valid_dbs) > 1:
        return len(valid_dbs), 0, None, "CacheMapping 目录中存在多个冲突的索引库，无法安全确定归属。"
    if saw_permission_error:
        return 0, 0, None, "无权限读取 CacheMapping 索引文件，请检查系统权限或退出占用程序。"
    return 0, 0, None, "CacheMapping 中未找到可读取的明文缓存索引（数据不完整或格式不兼容）。"


def validate_account_dir(path: Path | str) -> AccountValidation:
    """Validate whether a directory is a usable WeCom account cache directory."""
    target = Path(path)
    try:
        exists = target.exists()
    except PermissionError:
        return AccountValidation(False, "permission_denied", "无权限访问该账号目录。")
    except OSError:
        return AccountValidation(False, "missing", "无法访问该账号目录，请检查路径或磁盘状态。")

    if not exists or not target.is_dir():
        return AccountValidation(False, "missing", "账号目录不存在或已被移动。")

    try:
        # Probe directory readability early so permission errors are reported accurately.
        next(target.iterdir(), None)
    except PermissionError:
        return AccountValidation(False, "permission_denied", "当前系统账户无权限访问该目录。")
    except OSError:
        return AccountValidation(False, "incomplete", "账号目录读取失败，请检查目录是否损坏或被占用。")

    mapping_dir = target / "CacheMapping"
    try:
        has_mapping = mapping_dir.is_dir()
    except PermissionError:
        return AccountValidation(False, "permission_denied", "无权限访问 CacheMapping 子目录。")

    if not has_mapping:
        return AccountValidation(
            False,
            "incomplete",
            "该目录缺少 CacheMapping 缓存索引目录，不是完整的企微聊天账号目录。",
        )

    valid_dbs, rows, max_ts, err = _inspect_cache_mapping(mapping_dir)
    if valid_dbs != 1:
        status = "permission_denied" if "无权限" in err else "incomplete"
        return AccountValidation(False, status, err, mapping_db_count=valid_dbs)

    has_cache = (target / "Cache").is_dir()
    has_data = (target / "Data").is_dir()
    cfg = _read_plaintext_config(target)
    has_login, detected_name, detected_corp, corp_id_masked = _extract_plaintext_meta(cfg)
    is_numeric = target.name.isdigit() and len(target.name) >= 6

    # Distinguish high-confidence verified accounts from directories that need user confirmation.
    if is_numeric and (has_cache or has_data) and (rows > 0 or bool(detected_name)):
        status = "verified"
        reason = "已验证为有效的企微账号缓存目录。"
    else:
        status = "needs_confirm"
        if not is_numeric:
            reason = "包含有效缓存索引，但目录不是标准企微账号编号，需人工确认。"
        elif rows == 0 and not has_login:
            reason = "缓存索引为空且缺少登录配置信息，需确认是否为当前账号。"
        elif rows == 0:
            reason = "该账号缓存索引为空（暂无聊天媒体记录），请确认是否为当前使用账号。"
        else:
            reason = "已找到有效缓存索引，但缺少部分辅助目录，请确认后使用。"

    return AccountValidation(
        valid=True,
        status=status,
        reason=reason,
        mapping_db_count=1,
        mapping_rows=rows,
        last_active_ts=max_ts,
        has_cache_dir=has_cache,
        has_data_dir=has_data,
        has_config_login=has_login,
        is_numeric_id=is_numeric,
        detected_name=detected_name,
        detected_corp=detected_corp,
        corp_id_masked=corp_id_masked,
    )


def _same_path(a: Path | str | None, b: Path | str | None) -> bool:
    if not a or not b:
        return False
    try:
        return Path(a).resolve() == Path(b).resolve()
    except OSError:
        return str(a).strip().lower() == str(b).strip().lower()


def build_account_entry(
    path: Path | str,
    *,
    aliases: dict[str, str] | None = None,
    bound_path: str | None = None,
    last_used_path: str | None = None,
) -> DiscoveredAccount:
    """Validate a single directory and wrap it into a DiscoveredAccount."""
    p = Path(path)
    val = validate_account_dir(p)
    key = account_key(p)
    alias = (aliases or {}).get(key, "").strip()
    raw_id = p.name
    return DiscoveredAccount(
        path=p,
        key=key,
        raw_id=raw_id,
        masked_id=mask_identifier(raw_id),
        brief_dir=brief_path_label(p),
        status=val.status,
        usable=val.valid,
        reason=val.reason,
        detected_name=val.detected_name,
        detected_corp=val.detected_corp,
        corp_id_masked=val.corp_id_masked,
        alias=alias,
        mapping_rows=val.mapping_rows,
        last_active_ts=val.last_active_ts,
        has_cache_dir=val.has_cache_dir,
        has_data_dir=val.has_data_dir,
        has_config_login=val.has_config_login,
        is_bound=_same_path(p, bound_path),
        is_last_used=_same_path(p, last_used_path),
    )


def scan_accounts(
    cache_root: Path | str,
    *,
    aliases: dict[str, str] | None = None,
    bound_path: str | None = None,
    last_used_path: str | None = None,
) -> ScanReport:
    """Scan a WXWork root directory (or a direct account directory) for WeCom accounts."""
    root = Path(cache_root)
    try:
        exists = root.exists()
    except PermissionError:
        return ScanReport(root, False, False, error="无权限访问企业微信数据目录，请检查系统权限或手动指定目录。")
    except OSError:
        return ScanReport(root, False, False, error="无法访问企业微信数据目录，请检查路径或手动指定目录。")

    if not exists or not root.is_dir():
        return ScanReport(
            root,
            False,
            False,
            error="未找到企业微信本地数据目录（WXWork）。请确认已登录企微，或点击“手动选择账号目录”。",
        )

    # Support the case where cache_root itself points directly to a single account directory.
    if (root / "CacheMapping").is_dir():
        entry = build_account_entry(root, aliases=aliases, bound_path=bound_path, last_used_path=last_used_path)
        accounts = [entry] if entry.usable else []
        incomplete = [] if entry.usable else [entry]
        return ScanReport(root, True, True, accounts=accounts, incomplete_accounts=incomplete)

    try:
        children = sorted(root.iterdir(), key=lambda item: item.name)
    except PermissionError:
        return ScanReport(root, True, False, error="无权限读取企业微信数据目录，请以有权限的账户运行或手动指定目录。")
    except OSError:
        return ScanReport(root, True, False, error="读取企业微信数据目录失败，请检查目录状态或手动指定目录。")

    usable: list[DiscoveredAccount] = []
    incomplete: list[DiscoveredAccount] = []

    for child in children:
        try:
            if not child.is_dir():
                continue
        except OSError:
            continue

        lower_name = child.name.lower()
        if lower_name in NON_ACCOUNT_DIRS:
            continue

        # Only evaluate directories that look like candidates: have CacheMapping, Config.cfg, or numeric ID.
        has_mapping = False
        has_cfg = False
        try:
            has_mapping = (child / "CacheMapping").is_dir()
            has_cfg = (child / "Config.cfg").is_file()
        except PermissionError:
            entry = DiscoveredAccount(
                path=child,
                key=account_key(child),
                raw_id=child.name,
                masked_id=mask_identifier(child.name),
                brief_dir=brief_path_label(child),
                status="permission_denied",
                usable=False,
                reason="无权限访问该目录。",
                is_bound=_same_path(child, bound_path),
                is_last_used=_same_path(child, last_used_path),
            )
            incomplete.append(entry)
            continue
        except OSError:
            continue

        is_numeric = child.name.isdigit() and len(child.name) >= 6
        if not (has_mapping or is_numeric or has_cfg):
            continue

        entry = build_account_entry(child, aliases=aliases, bound_path=bound_path, last_used_path=last_used_path)
        if entry.usable:
            usable.append(entry)
        else:
            incomplete.append(entry)

    # If the user previously bound a manual directory outside cache_root, include it if still usable.
    if bound_path and not any(_same_path(a.path, bound_path) for a in usable):
        manual_entry = build_account_entry(
            bound_path, aliases=aliases, bound_path=bound_path, last_used_path=last_used_path
        )
        if manual_entry.usable:
            usable.append(manual_entry)

    # Sort: bound/last-used first, then verified before needs_confirm, then most recently active, then row count.
    usable.sort(
        key=lambda a: (
            0 if a.is_bound else 1,
            0 if a.status == "verified" else 1,
            -(a.last_active_ts or 0),
            -a.mapping_rows,
            a.masked_id,
        )
    )
    return ScanReport(root, True, True, accounts=usable, incomplete_accounts=incomplete)


@dataclass
class AccountResolution:
    """Decision returned when resolving the active ordinary-message WeCom account."""

    state: str  # "bound", "auto_bound", "invalid_bound", "multiple", "needs_confirm", "none"
    account: DiscoveredAccount | None
    report: ScanReport
    message: str
    invalid_reason: str = ""


def resolve_account(
    cache_root: Path | str,
    bound_path: str | None = None,
    *,
    aliases: dict[str, str] | None = None,
    auto_select_single: bool = True,
) -> AccountResolution:
    """Resolve the active WeCom account with safe single-account auto-selection."""
    report = scan_accounts(cache_root, aliases=aliases, bound_path=bound_path, last_used_path=bound_path)

    # 1. Existing bound account takes precedence if still valid.
    if bound_path:
        entry = next((a for a in report.usable_accounts if _same_path(a.path, bound_path)), None)
        if entry is not None:
            return AccountResolution(
                state="bound",
                account=entry,
                report=report,
                message=f"当前已绑定：{entry.display_title}",
            )
        validation = validate_account_dir(bound_path)
        if validation.valid:
            entry = build_account_entry(
                bound_path, aliases=aliases, bound_path=bound_path, last_used_path=bound_path
            )
            return AccountResolution(
                state="bound",
                account=entry,
                report=report,
                message=f"当前已绑定：{entry.display_title}",
            )
        return AccountResolution(
            state="invalid_bound",
            account=None,
            report=report,
            message=f"原绑定账号已失效（{validation.reason}），请重新选择企微账号。",
            invalid_reason=validation.reason,
        )

    # 2. No account bound yet: inspect discovered accounts.
    usable = report.usable_accounts
    if not usable:
        if report.error:
            msg = report.error
        elif report.incomplete_accounts:
            msg = f"检测到 {len(report.incomplete_accounts)} 个不完整或不可读的企微目录，未发现可用账号，请手动选择目录。"
        else:
            msg = "未自动发现可用的企微账号，请确认已登录企微或手动选择账号目录。"
        return AccountResolution(state="none", account=None, report=report, message=msg)

    if len(usable) == 1:
        sole = usable[0]
        if auto_select_single and sole.status == "verified":
            return AccountResolution(
                state="auto_bound",
                account=sole,
                report=report,
                message=f"已自动识别并绑定唯一企微账号：{sole.display_title}",
            )
        return AccountResolution(
            state="needs_confirm",
            account=sole,
            report=report,
            message=f"发现 1 个待确认企微账号（{sole.display_title}），请确认后绑定。",
        )

    return AccountResolution(
        state="multiple",
        account=None,
        report=report,
        message=f"已自动发现 {len(usable)} 个企微账号，请选择当前要导出的账号。",
    )
