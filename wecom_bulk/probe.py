"""Bounded, read-only probes. Does not open encrypted/non-SQLite databases."""
import argparse
from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3
import time
import zipfile


def schemas(account: Path, output: Path):
    selected = list((account / "CacheMapping").glob("*.db"))
    selected += [account / "Data" / name for name in ("message.db", "file.db", "session.db", "msg.db", "forever_store.db")]
    result = []
    for path in selected:
        if not path.is_file():
            continue
        with path.open("rb") as stream:
            header = stream.read(16)
        row = {"name": str(path.relative_to(account)), "sqlite_plaintext_header": header == b"SQLite format 3\0", "bytes": path.stat().st_size}
        if row["sqlite_plaintext_header"]:
            try:
                with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=1)) as connection:
                    connection.execute("PRAGMA query_only=ON")
                    names = [value[0] for value in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")]
                    row["tables"] = [{"name": name, "columns": list(connection.execute('PRAGMA table_info("' + name.replace('"', '""') + '")'))} for name in names]
            except Exception as exc:
                row["error"] = str(exc)
        result.append(row)
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return result


def backup_mvp(folder: Path, output: Path):
    output.mkdir(parents=True, exist_ok=True)
    path = output / (time.strftime("mvp-source-%Y%m%d-%H%M%S") + ".zip")
    selected = [folder / name for name in (".gitignore", "README.md", "PROJECT_STATUS.md", "requirements.txt", "启动工具.cmd", "诊断窗口.cmd")]
    selected.extend((folder / "wecom_export").glob("*.py"))
    selected.extend((folder / "wecom_export").glob("*.ps1"))
    selected.extend((folder / "tests").glob("*.py"))
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        for source in selected:
            if source.is_file():
                archive.write(source, source.relative_to(folder))
    with zipfile.ZipFile(path) as archive:
        assert archive.testzip() is None
    with path.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    return {"path": str(path), "sha256": digest, "files": len(selected)}


from .paths import default_home


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--account", type=Path)
    parser.add_argument("--backup", action="store_true")
    args = parser.parse_args()
    output = default_home() / "research"
    output.mkdir(parents=True, exist_ok=True)
    if args.backup:
        print(json.dumps(backup_mvp(Path.cwd(), output / "mvp-backup")))
    if args.account:
        print(json.dumps(schemas(args.account, output / "database-header-schema.json"), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
