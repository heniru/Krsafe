"""경로, 비공개 파일 쓰기, 잠금, 감사 로그, 이벤트 출력."""
from __future__ import annotations

import fcntl
import json
import os
import sys
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path


def home() -> Path:
    """설정·프로필·세션이 저장되는 폴더 (기본 ~/.config/krsafe, 권한 700)."""
    root = Path(os.environ.get("KRSAFE_HOME") or Path.home() / ".config" / "krsafe")
    root.mkdir(parents=True, exist_ok=True)
    _private_dir(root)
    return root


def subdir(name: str) -> Path:
    path = home() / name
    path.mkdir(parents=True, exist_ok=True)
    _private_dir(path)
    return path


def _private_dir(path: Path) -> None:
    try:
        os.chmod(path, 0o700)
    except OSError:
        pass


def write_private(path: Path, data: bytes | str) -> None:
    """권한 600으로 원자적 저장."""
    if isinstance(data, str):
        data = data.encode("utf-8")
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def read_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def write_json(path: Path, value) -> None:
    write_private(path, json.dumps(value, ensure_ascii=False, indent=2))


def remove(path: Path) -> None:
    try:
        path.unlink()
    except OSError:
        pass


def now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


# ---------------------------------------------------------------- 잠금

@contextmanager
def file_lock(name: str, timeout: float = 30.0):
    """같은 컴퓨터에서 두 명령이 같은 일을 동시에 하지 않게 한다."""
    path = home() / f"{name}.lock"
    fh = open(path, "a")
    deadline = time.time() + timeout
    try:
        while True:
            try:
                fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.time() >= deadline:
                    raise TimeoutError(f"다른 krsafe 명령이 실행 중입니다 ({name}).")
                time.sleep(0.2)
        yield
    finally:
        try:
            fcntl.flock(fh, fcntl.LOCK_UN)
        finally:
            fh.close()


def hold_lock(name: str):
    """프로세스가 살아 있는 동안 잠금을 쥔다. 이미 잡혀 있으면 None."""
    fh = open(home() / f"{name}.lock", "a")
    try:
        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        fh.close()
        return None
    return fh


# ---------------------------------------------------------------- 감사 로그

AUDIT_MAX = 2_000_000  # 2MB가 넘으면 한 번 돌린다


def audit(action: str, **fields) -> None:
    """무슨 일이 언제 있었는지만 적는다. 쿠키·토큰·QR 내용은 절대 적지 않는다."""
    path = home() / "audit.log"
    record = {"at": now(), "action": action, **{k: v for k, v in fields.items() if v not in (None, "", [])}}
    try:
        if path.exists() and path.stat().st_size > AUDIT_MAX:
            os.replace(path, path.with_suffix(".log.1"))
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        with os.fdopen(fd, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")
    except OSError:
        pass


def read_audit(limit: int = 30) -> list[dict]:
    path = home() / "audit.log"
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    out = []
    for line in lines[-limit:]:
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out


# ---------------------------------------------------------------- 이벤트 출력

class Emitter:
    """이벤트를 JSON 줄(에이전트용) 또는 한국어 안내문(사람용)으로 내보낸다."""

    def __init__(self, as_json: bool, sink=None, log: Path | None = None):
        self.as_json = as_json
        self.sink = sink or sys.stdout
        self.log = log

    def __call__(self, event: str, **fields) -> dict:
        record = {"event": event, **{k: v for k, v in fields.items() if v not in (None, "", [])}}
        line = json.dumps(record, ensure_ascii=False)
        if self.log is not None:
            fd = os.open(self.log, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
            with os.fdopen(fd, "a", encoding="utf-8") as fh:
                fh.write(line + "\n")
        if self.as_json:
            print(line, file=self.sink, flush=True)
        else:
            text = human(record)
            if text:
                print(text, file=self.sink, flush=True)
        return record


def human(r: dict) -> str:
    name = r.get("label") or r.get("service") or ""
    kind = r["event"]
    if kind == "qr":
        lines = [f"\n[{name}] QR 코드가 준비됐습니다 ({r.get('n', 1)}번째). {r.get('app', '')}".rstrip()]
        if r.get("ascii"):
            lines.append(r["ascii"])
        lines.append(f"  QR 이미지: {r.get('qr_png')}")
        if r.get("numbers"):
            lines.append(f"  화면에 표시된 숫자: {', '.join(r['numbers'])} (앱에서 같은 숫자를 선택)")
        if r.get("remaining"):
            lines.append(f"  남은 시간: {r['remaining']}")
        return "\n".join(lines)
    if kind == "screen":
        extra = f" 숫자: {', '.join(r['numbers'])}" if r.get("numbers") else ""
        return f"[{name}] 화면이 바뀌었습니다.{extra}\n  화면 캡처: {r.get('screen_png')}\n  {r.get('text', '')[:200]}"
    if kind == "logged_in":
        mark = "" if r.get("verified", True) else " (검증은 못 했습니다. `krsafe status`로 확인하세요)"
        return f"[{name}] 로그인 완료{mark}"
    if kind == "already_logged_in":
        return f"[{name}] 이미 로그인되어 있습니다."
    if kind == "timeout":
        return f"[{name}] 시간 안에 로그인이 완료되지 않았습니다. 다시 실행해 주세요."
    if kind == "error":
        return f"[{name}] 오류: {r.get('message')}"
    if kind == "info":
        return f"[{name}] {r.get('message')}" if name else str(r.get("message"))
    return ""
