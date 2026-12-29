"""Local jobs and user-requested, checksum-bound resource completion."""
from __future__ import annotations
import hashlib
import json
from pathlib import Path
import shutil
import threading
import time
import uuid
import os

from .accounts import (
    AccountResolution,
    DiscoveredAccount,
    account_key,
    build_account_entry,
    resolve_account,
    validate_account_dir,
)
from .control import check
from .export import export, parse, one
from .cache_probe import strings
from .paths import default_home
from .wire import fields, clipboard_messages


def atomic_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    pending = path.with_name(f"{path.name}.{uuid.uuid4().hex[:8]}.tmp")
    try:
        pending.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        pending.replace(path)
    finally:
        pending.unlink(missing_ok=True)


class Service:
    def __init__(self, home=None):
        self.home = Path(home) if home else default_home()
        self.state = self.home / "state"
        self.state.mkdir(parents=True, exist_ok=True)
        self._settings_lock = threading.RLock()
        self.settings = {
            "output": str(self.home / "exports"),
            "cache_root": self.default_cache_root(),
            "orca_enabled": False,
            "orca_bot_name": os.environ.get("WECOM_ORCA_BOT_NAME", ""),
            "account_aliases": {},
            "ordinary_account_meta": {},
        }
        settings_path = self.state / "settings.json"
        if settings_path.exists():
            try:
                loaded = json.loads(settings_path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    self.settings.update(loaded)
                else:
                    raise ValueError("settings.json root is not an object")
            except (OSError, json.JSONDecodeError, ValueError):
                corrupt = settings_path.with_name(f"settings.json.corrupt-{int(time.time())}")
                try:
                    settings_path.replace(corrupt)
                except OSError:
                    pass
        if not isinstance(self.settings.get("account_aliases"), dict):
            self.settings["account_aliases"] = {}
        if not isinstance(self.settings.get("ordinary_account_meta"), dict):
            self.settings["ordinary_account_meta"] = {}

    @staticmethod
    def default_cache_root():
        try:
            from win32com.shell import shell, shellcon
            return str(Path(shell.SHGetFolderPath(0, shellcon.CSIDL_PERSONAL, None, 0)) / "WXWork")
        except Exception:
            return str(Path.home() / "Documents" / "WXWork")

    def get_setting(self, key: str, default=None):
        with self._settings_lock:
            value = self.settings.get(key, default)
            return dict(value) if isinstance(value, dict) else value

    def update_settings(self, **kwargs):
        with self._settings_lock:
            self.settings.update(kwargs)
            self.save_settings()

    def save_settings(self):
        with self._settings_lock:
            atomic_json(self.state / "settings.json", dict(self.settings))

    def account_aliases(self) -> dict[str, str]:
        with self._settings_lock:
            raw = self.settings.get("account_aliases")
            return (
                {str(k): str(v) for k, v in raw.items() if isinstance(v, str) and v.strip()}
                if isinstance(raw, dict)
                else {}
            )

    def _set_alias_locked(self, account_path: Path | str, alias: str) -> tuple[dict[str, str], str, str]:
        clean = alias.strip()[:40]
        aliases = self.account_aliases()
        key = account_key(account_path)
        if clean:
            aliases[key] = clean
        else:
            aliases.pop(key, None)
        self.settings["account_aliases"] = aliases
        return aliases, key, clean

    def set_account_alias(self, account_path: Path | str, alias: str) -> str:
        with self._settings_lock:
            aliases, key, clean = self._set_alias_locked(account_path, alias)
            bound = self.settings.get("ordinary_account")
            if bound and account_key(bound) == key:
                meta = dict(self.settings.get("ordinary_account_meta") or {})
                entry = build_account_entry(bound, aliases=aliases, bound_path=bound, last_used_path=bound)
                meta["display_name"] = entry.display_title
                self.settings["ordinary_account_meta"] = meta
            self.save_settings()
        return clean

    def bind_ordinary_account(
        self,
        account_path: Path | str,
        *,
        source: str = "selected",
        alias: str | None = None,
    ) -> DiscoveredAccount:
        target = Path(account_path)
        validation = validate_account_dir(target)
        if not validation.valid:
            raise ValueError(validation.reason)
        with self._settings_lock:
            if alias is not None:
                aliases, _, _ = self._set_alias_locked(target, alias)
            else:
                aliases = self.account_aliases()
            resolved_str = str(target)
            entry = build_account_entry(
                target,
                aliases=aliases,
                bound_path=resolved_str,
                last_used_path=resolved_str,
            )
            self.settings["ordinary_account"] = resolved_str
            self.settings["ordinary_account_meta"] = {
                "key": entry.key,
                "masked_id": entry.masked_id,
                "display_name": entry.display_title,
                "brief_dir": entry.brief_dir,
                "source": source,
                "bound_at": int(time.time()),
            }
            self.save_settings()
            return entry

    def resolve_ordinary_account(self, *, auto_bind: bool = True) -> AccountResolution:
        with self._settings_lock:
            cache_root = self.settings["cache_root"]
            bound = self.settings.get("ordinary_account") or None
            aliases = self.account_aliases()
        resolution = resolve_account(
            cache_root,
            bound_path=bound,
            aliases=aliases,
            auto_select_single=auto_bind,
        )
        if auto_bind and resolution.state == "auto_bound" and resolution.account is not None:
            with self._settings_lock:
                # Only auto-bind if user hasn't concurrently bound another account during scan.
                if not self.settings.get("ordinary_account"):
                    entry = resolution.account
                    resolved_str = str(entry.path)
                    entry.is_bound = True
                    entry.is_last_used = True
                    self.settings["ordinary_account"] = resolved_str
                    self.settings["ordinary_account_meta"] = {
                        "key": entry.key,
                        "masked_id": entry.masked_id,
                        "display_name": entry.display_title,
                        "brief_dir": entry.brief_dir,
                        "source": "auto",
                        "bound_at": int(time.time()),
                    }
                    self.save_settings()
                    for item in resolution.report.accounts:
                        if item.key == entry.key:
                            item.is_bound = True
                            item.is_last_used = True
        return resolution

    def account_for(self, data):
        roots = clipboard_messages(data)
        if len(roots) != 1:
            raise ValueError("为避免目标混淆，每次只支持复制一张合并记录卡片。")
        own_id = one(fields(roots[0]), 5)
        if own_id == 0 and one(fields(roots[0]), 7) == 4:
            selected = self.get_setting("ordinary_account")
            if selected:
                val = validate_account_dir(selected)
                if val.valid:
                    # User-selected account only. Sender IDs must never choose an account.
                    return Path(selected)
                raise ValueError(f"已绑定的企微账号目录已失效（{val.reason}），请点击“切换账号”重新绑定。")
            resolution = self.resolve_ordinary_account(auto_bind=True)
            if resolution.state in ("bound", "auto_bound") and resolution.account is not None:
                return resolution.account.path
            raise ValueError("这份记录缺少当前账号标识，请先在主界面选择并绑定企微账号。")
        if not isinstance(own_id, int) or own_id <= 0:
            raise ValueError("整卡没有可验证的当前账号标识。")
        root = Path(self.get_setting("cache_root"))
        account = root if root.name == str(own_id) else root / str(own_id)
        if not (account / "CacheMapping").is_dir():
            raise ValueError("未找到当前整卡对应的账号缓存。请用“缓存位置”选择 WXWork 根目录，然后重试。")
        return account

    def last_job(self):
        path = self.state / "last-job.json"
        if not path.exists():
            return None
        try:
            pointer = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(pointer, dict) or not pointer.get("jobdir"):
                return None
            jobdir = Path(pointer["jobdir"]).resolve()
            if not jobdir.is_relative_to((self.state / "jobs").resolve()):
                return None
            job = json.loads((jobdir / "job.json").read_text(encoding="utf-8"))
            if not isinstance(job, dict):
                return None
            self.resolve_archived_job(job)
            return job
        except (OSError, json.JSONDecodeError, ValueError, KeyError, TypeError):
            return None

    def resolve_archived_job(self, job):
        reference=job.get('project_archive')
        if reference and job.get('archived_snapshot') and job.get('result',{}).get('folder')==job['archived_snapshot']:
            from .projects import Projects
            store=Projects(self.home)
            try:
                project=store.get(reference['project_id'])
                batch=next(b for b in project['batches'] if b['id']==reference['batch_id'])
                old_root=Path(job['archived_snapshot']).parents[1]
                delivery=job.get('delivery_result',{})
                if delivery.get('path') and Path(delivery['path']).is_relative_to(old_root):
                    delivery['path']=str(Path(project['root'])/Path(delivery['path']).relative_to(old_root))
                current=str(Path(project['root'])/'客户资料'/batch['name'])
                job['result']['folder']=current;job['archived_snapshot']=current
            except (KeyError,StopIteration):pass

    def new_job(self, data, acquisition):
        parsed = parse(data)
        account = self.account_for(data)
        acquisition=dict(acquisition)
        root_fields=fields(clipboard_messages(data)[0])
        acquisition['content_kind']='ordinary' if one(root_fields,5)==0 and one(root_fields,1,0)==0 else 'merged'
        folder = self.state / "jobs" / (time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:8])
        folder.mkdir(parents=True, exist_ok=False)
        card = folder / "card.bin"
        card.write_bytes(data)
        job = {"jobdir": str(folder), "card": str(card), "sha256": hashlib.sha256(data).hexdigest(),
               "account": str(account), "acquisition": acquisition, "entries": len(parsed["messages"]), "result": None,
               "imports": [], "archive_cleanup_allowed": True}
        atomic_json(folder / "job.json", job)
        return job

    def run(self, job, cancel=None, progress=None):
        self.resolve_archived_job(job)
        card = Path(job["card"])
        data = card.read_bytes()
        if hashlib.sha256(data).hexdigest() != job["sha256"]:
            raise ValueError("本机保存的整卡发生变化，未继续导出。")
        if job.get('archived_snapshot') and job.get('result',{}).get('folder') == job['archived_snapshot']:
            self.make_working_copy(job)
        existing = job["result"]["folder"] if job.get("result") else None
        output_root = Path(self.get_setting("output"))
        result = export(card, Path(job["account"]), output_root, cancel=cancel,
                        progress=progress, existing=existing, imports=job.get("imports", ()),
                        formal=True, acquisition=job["acquisition"])
        job["result"] = result
        if not result.get("previous_result_retained"):job.pop("delivery_result",None)
        atomic_json(Path(job["jobdir"]) / "job.json", job)
        atomic_json(self.state / "last-job.json", {"jobdir": job["jobdir"]})
        return result

    def make_working_copy(self, job, destination=None):
        from .projects import inventory
        original=Path(job['result']['folder']);before=inventory(original)
        configured_parent=Path(self.get_setting('output')).resolve()
        default_parent=(self.home/'exports').resolve()
        configured_parent.mkdir(parents=True,exist_ok=True)
        allowed_parents={configured_parent, default_parent}
        working=Path(destination).resolve() if destination else configured_parent/('副本-'+uuid.uuid4().hex[:12])
        if not any(working.is_relative_to(p) and working!=p for p in allowed_parents):
            raise ValueError('工作副本必须位于软件导出目录。')
        shutil.copytree(original,working)
        if inventory(working)!=before:raise ValueError('工作副本校验失败，已归档资料保持不变。')
        job['result']['folder']=str(working);job['archive_cleanup_allowed']=True
        atomic_json(Path(job['jobdir'])/'job.json',job)
        return str(working)

    def release_archived_staging(self, job, target):
        """Release only new, verified, software-owned staging; never historical exports."""
        from .projects import inventory
        source=Path(job['result']['folder']).resolve(strict=True)
        target=Path(target).resolve(strict=True)
        if source==target:return
        files=inventory(source)
        if inventory(target)!=files:raise ValueError('归档校验不一致，原导出资料已保留。')
        job['archived_snapshot']=str(target);job['result']['folder']=str(target)
        atomic_json(Path(job['jobdir'])/'job.json',job)
        owned=(self.home/'exports').resolve()
        if job.get('archive_cleanup_allowed') and source.is_relative_to(owned) and source!=owned and not source.is_symlink() and not source.is_junction():
            actual={p.relative_to(source).as_posix() for p in source.rglob('*') if p.is_file()}
            if actual==set(files) and inventory(source)==files:
                shutil.rmtree(source)

    def prune_state(self, *, keep_jobs: int = 30, keep_originals: int = 200):
        """Conservatively prune old job snapshots while preserving active jobs and pending receipts."""
        try:
            protected_jobs: set[Path] = set()
            last_ptr = self.state / "last-job.json"
            if last_ptr.is_file():
                try:
                    ptr = json.loads(last_ptr.read_text(encoding="utf-8"))
                    if isinstance(ptr, dict) and ptr.get("jobdir"):
                        protected_jobs.add(Path(ptr["jobdir"]).resolve())
                except (OSError, json.JSONDecodeError, ValueError):
                    pass

            jobs_dir = self.state / "jobs"
            if jobs_dir.is_dir() and keep_jobs > 0:
                entries = [p for p in jobs_dir.iterdir() if p.is_dir()]
                entries.sort(key=lambda p: p.stat().st_mtime, reverse=True)
                for old_dir in entries[keep_jobs:]:
                    if old_dir.resolve() in protected_jobs:
                        continue
                    shutil.rmtree(old_dir, ignore_errors=True)

            # Collect originals still referenced by remaining jobs
            referenced_originals: set[Path] = set()
            if jobs_dir.is_dir():
                for job_file in jobs_dir.glob("*/job.json"):
                    try:
                        j = json.loads(job_file.read_text(encoding="utf-8"))
                        for imp in j.get("imports", []):
                            referenced_originals.add(Path(imp).resolve())
                    except (OSError, json.JSONDecodeError, ValueError):
                        pass

            orig_dir = self.state / "originals"
            if orig_dir.is_dir() and keep_originals > 0:
                files = [p for p in orig_dir.iterdir() if p.is_file()]
                files.sort(key=lambda p: p.stat().st_mtime, reverse=True)
                for old_file in files[keep_originals:]:
                    if old_file.resolve() in referenced_originals:
                        continue
                    old_file.unlink(missing_ok=True)
        except OSError:
            pass

    def import_originals(self, job, paths, cancel=None):
        data = Path(job["card"]).read_bytes()
        if hashlib.sha256(data).hexdigest() != job["sha256"]:
            raise ValueError("整卡状态校验失败")
        parsed = parse(data)
        expected = {}
        import re
        for entry in parsed["messages"]:
            if entry.get("expected_size"):
                hashes = {value.lower() for value in strings(entry["payload"]) if re.fullmatch(r"[a-fA-F0-9]{32}", value)}
                expected.setdefault(entry["expected_size"], set()).update(hashes)
        destination = self.state / "originals"
        destination.mkdir(exist_ok=True)
        accepted = ignored = 0
        for value in paths:
            check(cancel)
            source = Path(value)
            if not source.is_file() or source.stat().st_size not in expected:
                ignored += 1
                continue
            size = source.stat().st_size
            digest = hashlib.md5()
            with source.open("rb") as stream:
                while chunk := stream.read(1024 * 1024):
                    check(cancel)
                    digest.update(chunk)
            md5 = digest.hexdigest()
            if md5 not in expected[size]:
                ignored += 1
                continue
            target = destination / (md5 + source.suffix.lower())
            if not target.exists():
                pending = target.with_name(target.name + "." + uuid.uuid4().hex[:8] + ".part")
                try:
                    with source.open("rb") as stream, pending.open("xb") as output:
                        copied = hashlib.md5()
                        while chunk := stream.read(1024 * 1024):
                            check(cancel)
                            output.write(chunk)
                            copied.update(chunk)
                    if copied.hexdigest() != md5:
                        raise ValueError("选择的原图在复制期间改变")
                    pending.replace(target)
                finally:
                    pending.unlink(missing_ok=True)
            if str(target) not in job["imports"]:
                job["imports"].append(str(target))
            accepted += 1
        atomic_json(Path(job["jobdir"]) / "job.json", job)
        return {"accepted": accepted, "ignored": ignored}
