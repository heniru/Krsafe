"""QR 로그인, 로그인 상태 확인, 세션 유지, 로그아웃.

QR 찾기·만료 감지·팝업 따라가기 흐름은 oswarld/muse-korea (Apache-2.0)의 flow.py를 바탕으로 했다.
바뀐 점: 쿠키를 직접 읽지 않고 게이트(KrSafe.saveState / KrSafe.logout)에 맡긴다.
로그인이 끝나면(성공·실패·시간 초과 모두) QR 이미지와 화면 캡처를 지운다.
쿠키 내보내기·가져오기 기능은 없앴다.
"""
from __future__ import annotations

import time
from pathlib import Path

from . import qr
from .core import audit, home, now, read_json, remove, subdir, write_json, write_private
from .services import Service
from .session import gate_call

EXPIRED = ("유효시간이 지났", "유효 시간이 지났", "만료되었", "만료됐", "시간이 초과", "시간 초과")
POLL = 1.5


def meta_path() -> Path:
    return home() / "meta.json"


def mark(service: Service, **fields) -> None:
    meta = read_json(meta_path(), {})
    meta.setdefault(service.name, {}).update(fields)
    write_json(meta_path(), meta)


def keep_one_tab(context, closing) -> None:
    """리눅스 크롬은 마지막 창이 닫히면 꺼지므로 탭 하나는 남긴다."""
    others = [p for p in context.pages if p is not closing and not p.is_closed()]
    if not others:
        context.new_page().goto("about:blank")


def persist(browser) -> None:
    try:
        gate_call(browser, "KrSafe.saveState")
    except Exception:
        pass


# ---------------------------------------------------------------- 상태 확인

def check(context, service: Service, click: bool = False):
    """로그인 상태면 True, 아니면 False, 판단할 수 없으면(차단·오류) None."""
    page = context.new_page()
    try:
        response = page.goto(service.check_url, wait_until="domcontentloaded", timeout=30000)
        page.wait_for_timeout(2500)  # 스크립트로 튕기는 사이트를 기다린다
        if response is not None and response.status >= 400:
            return None
        if service.on_login_page(page.url):
            return False
        if service.ready_text:
            deadline = time.time() + 8
            while service.ready_text not in page.inner_text("body"):
                if time.time() >= deadline:
                    return None
                page.wait_for_timeout(400)
        if service.out_selector and page.locator(service.out_selector).count():
            return False
        if click:
            for text in service.keepalive_click:
                _click(page, text, wait=0)
        if service.in_text:
            return service.in_text in page.inner_text("body")
        return True
    except Exception:
        return None
    finally:
        keep_one_tab(context, page)
        page.close()


def keepalive(browser, context, services: list[Service]) -> list[dict]:
    """로그인해 둔 서비스를 한 번씩 방문해 세션을 연장한다."""
    meta = read_json(meta_path(), {})
    out = []
    for service in services:
        if not meta.get(service.name, {}).get("logged_in_at"):
            continue
        state = check(context, service, click=True)
        status = {True: "ok", False: "expired", None: "unknown"}[state]
        fields = {"last_check": now(), "status": status}
        if state:
            fields["last_ok"] = now()
        mark(service, **fields)
        out.append({"service": service.name, "label": service.label, "status": status})
    persist(browser)
    audit("keepalive", results={r["service"]: r["status"] for r in out})
    return out


def logout(browser, service: Service) -> int:
    """이 브라우저와 저장본에서 해당 서비스 쿠키를 지운다 (다른 기기의 로그인은 그대로다)."""
    removed = gate_call(browser, "KrSafe.logout", {"domains": service.domains}).get("removed", 0)
    meta = read_json(meta_path(), {})
    meta.pop(service.name, None)
    write_json(meta_path(), meta)
    audit("logout", service=service.name, removed=removed)
    return removed


# ---------------------------------------------------------------- QR 로그인

def _click(page, text: str, wait: float = 6.0) -> bool:
    """보이는 버튼·링크·글자를 찾아 누른다. 없으면 False."""
    deadline = time.time() + wait
    while True:
        for locator in (
            page.get_by_role("button", name=text, exact=True),
            page.get_by_role("link", name=text, exact=True),
            page.get_by_text(text, exact=True),
        ):
            try:
                for i in range(min(locator.count(), 5)):
                    item = locator.nth(i)
                    if not item.is_visible():
                        continue
                    try:
                        item.click(timeout=2500)
                    except Exception:
                        item.click(timeout=2500, force=True)
                    return True
            except Exception:
                continue
        if time.time() >= deadline:
            return False
        page.wait_for_timeout(400)


def _newest(context, known: set, fallback):
    """방금 열린 팝업(코레일의 카카오 창 등)이 있으면 그쪽을 본다."""
    fresh = [p for p in context.pages if p not in known and not p.is_closed()]
    for page in fresh:
        known.add(page)
    return fresh[-1] if fresh else fallback


def _open(context, service: Service, main, known: set):
    main.goto(service.login_url, wait_until="domcontentloaded", timeout=30000)
    main.wait_for_timeout(1500)
    active = main
    for text in service.steps:
        if _click(active, text):
            active.wait_for_timeout(1500)
            active = _newest(context, known, active)
    return active


def _shot(page, full: bool = False) -> bytes:
    return page.screenshot(full_page=full, timeout=15000)


def login(browser, context, service: Service, emit, timeout: float = 180, out: Path | None = None,
          force: bool = False) -> int:
    """QR을 띄우고 로그인될 때까지 기다린다. 0 성공, 2 시간 초과, 3 검증 못 함, 1 오류."""
    base = {"service": service.name, "label": service.label}
    out = out or subdir("qr")
    out.mkdir(parents=True, exist_ok=True)
    qr_png, screen_png = out / f"{service.name}-qr.png", out / f"{service.name}-screen.png"
    audit("login_start", service=service.name)

    if not force and service.name != "custom" and check(context, service):
        mark(service, logged_in_at=read_json(meta_path(), {}).get(service.name, {}).get("logged_in_at") or now(),
             last_ok=now(), status="ok")
        audit("login_result", service=service.name, result="already_logged_in")
        emit("already_logged_in", **base)
        return 0

    initial = set(context.pages)
    known = set(initial)
    main = context.new_page()
    known.add(main)
    result = "error"
    try:
        active = _open(context, service, main, known)
        deadline = time.time() + timeout
        last_payload, last_sig, last_screen_at = None, None, 0.0
        count, away, qr_seen_at, started = 0, 0, 0.0, time.time()

        while time.time() < deadline:
            if active.is_closed():
                active = main
            if main.is_closed():
                emit("error", message="로그인 창이 닫혔습니다.", **base)
                return 1
            active = _newest(context, known, active)

            url = active.url
            away = away + 1 if (url.startswith("http") and not service.on_login_page(url)) else 0
            if away >= 2:
                verified = True if service.name == "custom" else check(context, service)
                if verified or away >= 8:
                    mark(service, logged_in_at=now(), last_ok=now(), status="ok" if verified else "unknown")
                    persist(browser)
                    result = "logged_in" if verified else "unverified"
                    emit("logged_in", verified=bool(verified), **base)
                    return 0 if verified else 3

            try:
                png = _shot(active)
                found = qr.find_qr(png)
                if not found and count == 0:  # 화면 아래쪽에 있을 수 있다
                    whole = _shot(active, full=True)
                    found_whole = qr.find_qr(whole)
                    if found_whole:
                        png, found = whole, found_whole
                text = active.inner_text("body", timeout=5000)
            except Exception:
                time.sleep(POLL)
                continue
            lines = qr.focus(text)
            sig = qr.signature(" ".join(lines))
            hints = {"numbers": qr.numbers(lines), "remaining": qr.remaining(lines)}

            if found and found[0] != last_payload:
                last_payload, count, qr_seen_at = found[0], count + 1, time.time()
                write_private(qr_png, qr.crop_qr(png, found[1]))
                write_private(screen_png, png)
                audit("qr_issued", service=service.name, n=count)
                emit("qr", n=count, qr_png=str(qr_png), screen_png=str(screen_png), app=service.app,
                     ascii=None if emit.as_json else qr.ascii_qr(found[0]), **hints, **base)
                last_sig, last_screen_at = sig, time.time()
            elif found:
                qr_seen_at = time.time()
            elif sig != last_sig and time.time() - last_screen_at > 4 and time.time() - started > 6:
                write_private(screen_png, png)
                emit("screen", screen_png=str(screen_png), text=" / ".join(lines)[:500], **hints, **base)
                last_sig, last_screen_at = sig, time.time()

            if not found and count and any(m in text for m in EXPIRED) and time.time() - qr_seen_at > 3:
                clicked = [_click(active, t, wait=0 if i == 0 else 1.5) for i, t in enumerate(service.refresh)]
                if not any(clicked):
                    active = _open(context, service, main, known)
                qr_seen_at = time.time()
            time.sleep(POLL)

        result = "timeout"
        emit("timeout", **base)
        return 2
    except Exception as exc:
        emit("error", message=str(exc).splitlines()[0][:300] if str(exc) else type(exc).__name__, **base)
        return 1
    finally:
        audit("login_result", service=service.name, result=result)
        for path in (qr_png, screen_png):  # 로그인 QR은 끝나면 쓸모없고, 남겨 두면 위험하다
            remove(path)
        for page in known - initial:
            try:
                if not page.is_closed():
                    keep_one_tab(context, page)
                    page.close()
            except Exception:
                pass
