"""게이트(데몬) 켜기·끄기·상태, 그리고 게이트를 통해 브라우저에 붙기."""
from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from contextlib import contextmanager

from .core import audit, file_lock, home, read_json
from .daemon import session_path

MAX_MINUTES = 240


class SessionError(RuntimeError):
    pass


def _alive(pid) -> bool:
    try:
        pid = int(pid or 0)
    except (TypeError, ValueError):
        return False
    if pid <= 1:
        return False  # 0과 1은 프로세스 그룹·init 이다. 절대 대상으로 삼지 않는다
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    try:  # 끝났지만 거둬지지 않은 프로세스(좀비)는 죽은 것으로 본다
        with open(f"/proc/{pid}/stat") as fh:
            return fh.read().split(") ", 1)[1][:1] != "Z"
    except (OSError, IndexError):
        return True


def info() -> dict | None:
    """실행 중인 게이트 정보. 없거나 만료됐으면 None."""
    data = read_json(session_path(), None)
    if not data or not _alive(data.get("pid")):
        return None
    if time.time() >= data.get("expires_at", 0):
        return None
    return data


def public(data: dict | None) -> dict:
    """화면에 보여 줄 값. 접속 주소(토큰 포함)는 빼고 보여 준다."""
    if not data:
        return {"running": False}
    left = max(0, int(data["expires_at"] - time.time()))
    return {
        "running": True,
        "expires_in": "%d분 %02d초" % divmod(left, 60),
        "idle_minutes": data.get("idle_minutes"),
        "headless": data.get("headless"),
        "browser": data.get("browser"),
        "started_at": data.get("started_at"),
    }


def start(minutes: float = 30, idle_minutes: float = 10, headless: bool | None = None) -> dict:
    minutes = max(1.0, min(float(minutes), MAX_MINUTES))
    idle_minutes = max(0.5, min(float(idle_minutes), minutes))
    if headless is None:
        headless = os.environ.get("KRSAFE_HEADLESS") == "1"
    with file_lock("start", timeout=90):
        current = info()
        if current:
            return current
        command = [sys.executable, "-m", "krsafe", "_daemon", "--minutes", str(minutes), "--idle", str(idle_minutes)]
        if headless:
            command.append("--headless")
        err = open(home() / "gate.log", "ab")
        proc = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=err,
                                start_new_session=True)
        deadline = time.time() + 60
        while time.time() < deadline:
            current = info()
            if current:
                return current
            if proc.poll() is not None:
                tail = (home() / "gate.log").read_text(encoding="utf-8", errors="replace").strip().splitlines()[-3:]
                raise SessionError("브라우저를 띄우지 못했습니다. " + " / ".join(tail))
            time.sleep(0.25)
        proc.terminate()
        raise SessionError("브라우저가 60초 안에 준비되지 않았습니다.")


def stop() -> bool:
    data = read_json(session_path(), None)
    if not data or not _alive(data.get("pid")):
        return False
    os.kill(int(data["pid"]), signal.SIGTERM)
    deadline = time.time() + 20
    while time.time() < deadline and _alive(data["pid"]):
        time.sleep(0.25)
    if _alive(data["pid"]):  # 말을 안 들으면 강제로 끈다
        for key in ("browser_pid", "xvfb_pid", "pid"):
            if _alive(data.get(key)):
                try:
                    os.kill(int(data[key]), signal.SIGKILL)
                except OSError:
                    pass
        audit("session_killed")
    return True


@contextmanager
def connect(minutes: float = 10, idle_minutes: float = 1.5):
    """게이트를 거쳐 브라우저에 붙는다. 게이트가 없으면 잠깐 쓸 게이트를 띄운다.

    (browser, context) 를 넘긴다. 끝나면 연결만 끊고, 게이트는 쉬는 시간이 지나면 스스로 꺼진다.
    """
    from playwright.sync_api import sync_playwright

    data = info() or start(minutes, idle_minutes)
    pw = sync_playwright().start()
    try:
        try:
            browser = pw.chromium.connect_over_cdp(data["ws"], timeout=30000)
        except Exception as exc:
            raise SessionError(f"브라우저에 연결하지 못했습니다: {str(exc).splitlines()[0][:200]}") from exc
        if not browser.contexts:
            raise SessionError("브라우저에 기본 컨텍스트가 없습니다.")
        yield browser, browser.contexts[0]
    finally:
        pw.stop()


def gate_call(browser, method: str, params: dict | None = None) -> dict:
    """게이트 자체 명령(KrSafe.*)을 보낸다."""
    cdp = browser.new_browser_cdp_session()
    try:
        return cdp.send(method, params or {})
    finally:
        try:
            cdp.detach()
        except Exception:
            pass
