"""Local Windows OCR, used for layout and otherwise inaccessible metadata only."""
from __future__ import annotations
import json
from pathlib import Path
import queue
import subprocess
import tempfile
import threading


def _ocr_script_path() -> Path:
    try:
        from wecom_bulk.paths import resource_path
        return resource_path("wecom_export", "ocr.ps1", must_exist=True)
    except ImportError:
        script = Path(__file__).with_suffix(".ps1")
        if not script.is_file():
            raise FileNotFoundError(f"缺少本地 OCR 脚本：{script}")
        return script


class LocalOCR:
    def __init__(self, temp_root: str | Path | None = None):
        if temp_root is not None:
            root = Path(temp_root)
            root.mkdir(parents=True, exist_ok=True)
        else:
            root = Path(tempfile.gettempdir()) / "wecom-exporter-ocr"
            root.mkdir(parents=True, exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(prefix="ocr-", dir=str(root))
        self.folder = Path(self.temp.name)
        self.counter = 0
        self._lock = threading.Lock()
        ps_exe = Path(r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe")
        if not ps_exe.is_file():
            raise FileNotFoundError(f"未找到 Windows PowerShell：{ps_exe}")
        script_path = _ocr_script_path()
        self.proc = subprocess.Popen([
            str(ps_exe), "-NoProfile",
            "-File", str(script_path), "-Server"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", creationflags=subprocess.CREATE_NO_WINDOW)
        self.responses = queue.Queue()
        self.stderr = []
        def read():
            for line in self.proc.stdout:
                self.responses.put(line)
            self.responses.put(None)
        def errors():
            for line in self.proc.stderr:
                self.stderr.append(line)
        threading.Thread(target=read, daemon=True).start()
        threading.Thread(target=errors, daemon=True).start()

    def is_alive(self) -> bool:
        return self.proc.poll() is None

    def _terminate_proc(self):
        if self.proc.poll() is None:
            try:
                if self.proc.stdin:
                    self.proc.stdin.close()
            except OSError:
                pass
            try:
                self.proc.kill()
                self.proc.wait(timeout=3)
            except (OSError, subprocess.TimeoutExpired):
                pass

    def read(self, image, scale=2, evidence: Path | None = None):
        with self._lock:
            if not self.is_alive():
                raise RuntimeError("本地 OCR 服务已退出，请重新初始化。")
            self.counter += 1
            source = self.folder / f"{self.counter}.png"
            dest = source.with_suffix(".json")
            try:
                scale = min(scale, 2500 / max(1, max(image.size)))
                image.resize((max(1, round(image.width * scale)), max(1, round(image.height * scale)))).save(source)
                self.proc.stdin.write(json.dumps({"input": str(source), "output": str(dest)}, ensure_ascii=True) + "\n")
                self.proc.stdin.flush()
                try:
                    line = self.responses.get(timeout=25)
                except queue.Empty:
                    self._terminate_proc()
                    raise RuntimeError("本地 OCR 超时")
                if line is None:
                    raise RuntimeError("本地 OCR 服务退出：" + "".join(self.stderr)[-1000:])
                status = json.loads(line)
                if not status.get("ok"):
                    raise RuntimeError("本地 OCR 失败：" + status.get("error", ""))
                data = json.loads(dest.read_text(encoding="utf-8-sig"))
                valid_lines = []
                for row in data.get("lines", []):
                    words = row.get("words") or []
                    if not words:
                        continue
                    row["x"] = min(w["x"] for w in words) / scale
                    row["y"] = min(w["y"] for w in words) / scale
                    row["right"] = max(w["x"] + w["width"] for w in words) / scale
                    row["bottom"] = max(w["y"] + w["height"] for w in words) / scale
                    valid_lines.append(row)
                data["lines"] = valid_lines
                if evidence:
                    evidence.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
                return valid_lines
            finally:
                source.unlink(missing_ok=True)
                dest.unlink(missing_ok=True)

    def close(self):
        if self.proc.poll() is None:
            try:
                if self.proc.stdin:
                    self.proc.stdin.close()
            except OSError:
                pass
            try:
                self.proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                try:
                    self.proc.kill()
                    self.proc.wait(timeout=3)
                except (OSError, subprocess.TimeoutExpired):
                    pass
        try:
            self.temp.cleanup()
        except OSError:
            pass

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()
