"""크롬 실행 파일 찾기, 화면 없는 리눅스(VM)의 가상 화면, 크롬 실행 인자."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

MAC = [
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Chromium.app/Contents/MacOS/Chromium",
]
LINUX = ["google-chrome", "google-chrome-stable", "chromium", "chromium-browser"]


def find_browser() -> str | None:
    """시스템 Chrome을 먼저 찾고, 없으면 Playwright가 내려받은 Chromium을 쓴다."""
    forced = os.environ.get("KRSAFE_BROWSER")
    if forced:
        return forced if os.path.exists(forced) else shutil.which(forced)
    if sys.platform == "darwin":
        found = next((p for p in MAC if os.path.exists(p)), None)
    else:
        found = next((shutil.which(n) for n in LINUX if shutil.which(n)), None)
    return found or bundled_chromium()


def bundled_chromium() -> str | None:
    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as pw:
            path = pw.chromium.executable_path
        return path if path and os.path.exists(path) else None
    except Exception:
        return None


def has_display() -> bool:
    if sys.platform == "darwin":
        return True
    return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


def start_xvfb(env: dict) -> subprocess.Popen | None:
    """화면이 없는 리눅스에서 가상 화면을 띄운다 (네이버·쿠팡은 헤드리스 브라우저를 막는다)."""
    if not shutil.which("Xvfb"):
        return None
    for number in range(99, 120):
        if os.path.exists(f"/tmp/.X11-unix/X{number}") or os.path.exists(f"/tmp/.X{number}-lock"):
            continue
        proc = subprocess.Popen(
            ["Xvfb", f":{number}", "-screen", "0", "1280x900x24", "-nolisten", "tcp"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True,
        )
        time.sleep(0.6)
        if proc.poll() is None:
            env["DISPLAY"] = f":{number}"
            return proc
    return None


def chrome_args(binary: str, profile: Path, headless: bool) -> list[str]:
    """디버깅 포트(--remote-debugging-port)는 절대 열지 않는다. 파이프로만 붙는다."""
    args = [
        binary,
        f"--user-data-dir={profile}",
        "--remote-debugging-pipe",
        "--no-first-run",
        "--no-default-browser-check",
        "--lang=ko-KR",
        "--window-size=1280,900",
        "--disable-session-crashed-bubble",
        "--hide-crash-restore-bubble",
    ]
    if sys.platform == "darwin":
        args.append("--use-mock-keychain")
    else:
        args.append("--password-store=basic")
        args.append("--disable-dev-shm-usage")
        if hasattr(os, "geteuid") and os.geteuid() == 0:
            args.append("--no-sandbox")  # root로 도는 컨테이너에서는 크롬이 요구한다
    if headless:
        args.append("--headless=new")
    args.append("about:blank")
    return args
