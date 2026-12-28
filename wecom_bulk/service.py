"""Local jobs and user-requested, checksum-bound resource completion."""
from __future__ import annotations
import hashlib
import json
from pathlib import Path
import shutil
import time
import uuid
import os

from .control import check
from .export import export, parse, one
from .cache_probe import strings
from .paths import default_home
from .wire import fields, clipboard_messages


def atomic_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    pending = path.with_suffix(path.suffix + ".tmp")
    pending.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    pending.replace(path)


class Service:
    def __init__(self, home=None):
        self.home = Path(home) if home else default_home()
        self.state = self.home / "state"
        self.state.mkdir(parents=True, exist_ok=True)
        self.settings = {
            "output": str(self.home / "exports"),
            "cache_root": self.default_cache_root(),
            "orca_enabled": False,
            "orca_bot_name": os.environ.get("WECOM_ORCA_BOT_NAME", ""),
        }
        settings_path = self.state / "settings.json"
        if settings_path.exists():
            self.settings.update(json.loads(settings_path.read_text(encoding="utf-8")))

    @staticmethod
    def default_cache_root():
        from win32com.shell import shell, shellcon
        return str(Path(shell.SHGetFolderPath(0, shellcon.CSIDL_PERSONAL, None, 0)) / "WXWork")

    def save_settings(self):
        atomic_json(self.state / "settings.json", self.settings)

    def account_for(self, data):
        roots = clipboard_messages(data)
        if len(roots) != 1:
            raise ValueError("为避免目标混淆，每次只支持复制一张合并记录卡片。")
        own_id = one(fields(roots[0]), 5)
        if own_id == 0 and one(fields(roots[0]), 7) == 4:
            selected = self.settings.get('ordinary_account')
            if not selected or not (Path(selected) / 'CacheMapping').is_dir():
                raise ValueError('这份记录缺少当前账号标识，请先设置“普通消息账号”缓存目录（合并卡片也会使用此明确选择）。')
            # User-selected account only. Sender IDs must never choose an account.
            return Path(selected)
        if not isinstance(own_id, int) or own_id <= 0:
            raise ValueError("整卡没有可验证的当前账号标识。")
        root = Path(self.settings["cache_root"])
        account = root if root.name == str(own_id) else root / str(own_id)
        if not (account / "CacheMapping").is_dir():
            raise ValueError("未找到当前整卡对应的账号缓存。请用“缓存位置”选择 WXWork 根目录，然后重试。")
        return account

    def last_job(self):
        path = self.state / "last-job.json"
        if not path.exists():
            return None
        pointer = json.loads(path.read_text(encoding="utf-8"))
        jobdir = Path(pointer["jobdir"]).resolve()
        if not jobdir.is_relative_to((self.state / "jobs").resolve()):
            raise ValueError("任务状态路径异常")
        job=json.loads((jobdir / "job.json").read_text(encoding="utf-8"))
        self.resolve_archived_job(job)
        return job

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
        result = export(card, Path(job["account"]), Path(self.settings["output"]), cancel=cancel,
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
        parent=(self.home/'exports').resolve();parent.mkdir(parents=True,exist_ok=True)
        working=Path(destination).resolve() if destination else parent/('副本-'+uuid.uuid4().hex[:12])
        if not working.is_relative_to(parent) or working==parent:raise ValueError('工作副本必须位于软件导出目录。')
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
                pending = target.with_suffix(target.suffix + ".part")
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
