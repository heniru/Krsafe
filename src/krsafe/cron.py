"""세션 유지를 crontab에 등록·해제한다 (사용자가 직접 켤 때만)."""
from __future__ import annotations

import shutil
import subprocess
import sys

from .core import home

TAG = "# krsafe-keepalive"
MIN_INTERVAL = 20


def binary() -> str:
    return shutil.which("krsafe") or f"{sys.executable} -m krsafe"


def line(minutes: int, command: str | None = None) -> str:
    minutes = max(MIN_INTERVAL, min(59, int(minutes)))
    return f"*/{minutes} * * * * {command or binary()} keepalive --json >> {home() / 'keepalive.log'} 2>&1 {TAG}"


def merge(existing: str, entry: str | None) -> str:
    """기존 crontab에서 우리 줄만 바꾼다. 다른 줄은 그대로 둔다."""
    kept = [ln for ln in existing.splitlines() if TAG not in ln]
    if entry:
        kept.append(entry)
    return "\n".join(kept).strip("\n") + "\n" if kept else ""


def _read() -> str:
    result = subprocess.run(["crontab", "-l"], capture_output=True, text=True)
    return result.stdout if result.returncode == 0 else ""


def apply(entry: str | None) -> None:
    if not shutil.which("crontab"):
        raise RuntimeError("crontab이 없습니다. 세션 유지가 필요하면 `krsafe keepalive` 를 직접 실행하세요.")
    subprocess.run(["crontab", "-"], input=merge(_read(), entry), text=True, check=True)


def installed() -> str:
    if not shutil.which("crontab"):
        return ""
    return next((ln for ln in _read().splitlines() if TAG in ln), "")
