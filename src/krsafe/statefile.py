"""로그인 쿠키 저장본(state.json). 브라우저가 꺼지면 사라지는 세션 쿠키를 다음 실행 때 되살린다.

이 파일은 게이트(데몬)만 읽고 쓴다. 에이전트에게 내보내는 명령은 없다.
"""
from __future__ import annotations

import time
from pathlib import Path

from .core import home, now, read_json, write_json

KEYS = ("name", "value", "domain", "path", "httpOnly", "secure", "sameSite", "partitionKey")


def path() -> Path:
    return home() / "state.json"


def owns(domain: str, domains: list[str]) -> bool:
    host = (domain or "").lstrip(".").lower()
    return any(host == d or host.endswith("." + d) for d in domains)


def owned(cookies: list[dict], domains: list[str]) -> list[dict]:
    """등록된 서비스 도메인의 쿠키만 남긴다. 그 밖의 쿠키는 저장하지 않는다."""
    return [c for c in cookies if owns(c.get("domain", ""), domains)]


def save(cookies: list[dict], domains: list[str]) -> int:
    kept = owned(cookies, domains)
    write_json(path(), {"saved_at": now(), "cookies": kept})
    return len(kept)


def load() -> list[dict]:
    return read_json(path(), {}).get("cookies", [])


def restorable(saved: list[dict], present: list[dict], at: float | None = None) -> list[dict]:
    """저장본 중 아직 유효하고 브라우저에 없는 쿠키 (CDP Storage.setCookies 형식)."""
    at = time.time() if at is None else at
    have = {(c.get("name"), c.get("domain"), c.get("path")) for c in present}
    out = []
    for c in saved:
        if (c.get("name"), c.get("domain"), c.get("path")) in have:
            continue
        expires = c.get("expires", -1)
        if expires not in (-1, None) and expires <= at:
            continue
        item = {k: c[k] for k in KEYS if k in c}
        if expires not in (-1, None) and not c.get("session"):
            item["expires"] = expires
        out.append(item)
    return out


def forget(domains: list[str]) -> None:
    """특정 서비스 쿠키를 저장본에서도 지운다 (로그아웃)."""
    data = read_json(path(), {})
    data["cookies"] = [c for c in data.get("cookies", []) if not owns(c.get("domain", ""), domains)]
    write_json(path(), data)
