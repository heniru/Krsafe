"""네트워크·브라우저 없이 도는 단위 테스트. 브라우저 통합 테스트는 test_gate.py."""
import io
import json
import os
import stat

import pytest


@pytest.fixture(autouse=True)
def isolated_home(tmp_path, monkeypatch):
    monkeypatch.setenv("KRSAFE_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("KRSAFE_SKILLS", str(tmp_path / "skills"))
    yield tmp_path / "home"


# ---------------------------------------------------------------- guard

def test_cookie_dump_and_close_are_blocked():
    from krsafe import guard

    for method in ("Storage.getCookies", "Network.getAllCookies", "Network.getCookies", "Browser.close",
                   "Tethering.bind", "Target.exposeDevToolsProtocol"):
        assert guard.blocked_reason(method)
    for method in ("Page.navigate", "Runtime.evaluate", "Target.setAutoAttach", "Storage.setCookies", None):
        assert guard.blocked_reason(method) is None


def test_scrub_removes_cookie_headers_everywhere():
    from krsafe import guard

    msg = {"method": "Network.requestWillBeSentExtraInfo", "params": {
        "headers": {"Cookie": "NID_AUT=secret", "User-Agent": "x"},
        "associatedCookies": [{"cookie": {"name": "NID_AUT", "value": "secret"}}],
        "request": {"headers": {"cookie": "a=b", "Accept": "*/*"}},
        "response": {"headers": {"Set-Cookie": "a=b"}, "headersText": "Set-Cookie: a=b", "requestHeadersText": "Cookie: a"},
        "fetch": {"requestHeaders": [{"name": "Cookie", "value": "a=b"}, {"name": "Accept", "value": "*/*"}]},
    }}
    out = guard.scrub(msg)
    text = json.dumps(out)
    assert "secret" not in text and "a=b" not in text
    assert out["params"]["headers"] == {"User-Agent": "x"}
    assert out["params"]["request"]["headers"] == {"Accept": "*/*"}
    assert out["params"]["fetch"]["requestHeaders"] == [{"name": "Accept", "value": "*/*"}]
    assert "Cookie" in msg["params"]["headers"]  # 원본은 그대로


def test_origin_rule():
    from krsafe import guard

    assert guard.origin_allowed(None) and guard.origin_allowed("")
    assert not guard.origin_allowed("https://evil.example")
    assert not guard.origin_allowed("null")


# ---------------------------------------------------------------- services

def test_gov24_is_off_by_default_and_can_be_enabled():
    from krsafe import services

    gov = services.load()["gov24"]
    assert gov.sensitive and not services.enabled(gov)
    services.set_enabled("gov24", True)
    assert services.enabled(services.load()["gov24"])
    services.set_enabled("gov24", False)
    assert not services.enabled(services.load()["gov24"])
    assert services.enabled(services.load()["naver"])


def test_adhoc_requires_https():
    from krsafe import services

    with pytest.raises(ValueError):
        services.adhoc("http://example.com/login")
    assert services.adhoc("https://www.hometax.go.kr/login?x=1").domains == ["hometax.go.kr"]


def test_builtin_urls_are_https():
    from krsafe import services

    for s in services.BUILTIN:
        assert s.login_url.startswith("https://") and s.check_url.startswith("https://")


# ---------------------------------------------------------------- statefile

def test_state_keeps_only_service_domains_and_is_private(isolated_home):
    from krsafe import statefile

    cookies = [
        {"name": "NID_AUT", "value": "x", "domain": ".naver.com", "path": "/"},
        {"name": "ads", "value": "y", "domain": ".doubleclick.net", "path": "/"},
    ]
    assert statefile.save(cookies, ["naver.com"]) == 1
    assert [c["name"] for c in statefile.load()] == ["NID_AUT"]
    assert stat.S_IMODE(os.stat(statefile.path()).st_mode) == 0o600
    assert stat.S_IMODE(os.stat(isolated_home).st_mode) == 0o700
    statefile.forget(["naver.com"])
    assert statefile.load() == []


def test_restorable_skips_present_and_expired():
    from krsafe import statefile

    saved = [
        {"name": "a", "value": "1", "domain": ".x.com", "path": "/", "expires": -1, "session": True},
        {"name": "b", "value": "2", "domain": ".x.com", "path": "/", "expires": 100},
        {"name": "c", "value": "3", "domain": ".x.com", "path": "/", "expires": 5000},
    ]
    present = [{"name": "c", "domain": ".x.com", "path": "/"}]
    out = statefile.restorable(saved, present, at=1000)
    assert [c["name"] for c in out] == ["a"]
    assert "expires" not in out[0] and "size" not in out[0]


# ---------------------------------------------------------------- core / audit

def test_audit_never_raises_and_is_private(isolated_home):
    from krsafe import core

    core.audit("login_start", service="naver")
    core.audit("gate_blocked", method="Storage.getCookies")
    rows = core.read_audit()
    assert [r["action"] for r in rows] == ["login_start", "gate_blocked"]
    assert stat.S_IMODE(os.stat(isolated_home / "audit.log").st_mode) == 0o600


def test_file_lock_times_out():
    from krsafe import core

    held = core.hold_lock("x")
    assert held is not None
    with pytest.raises(TimeoutError):
        with core.file_lock("x", timeout=0.3):
            pass
    held.close()
    with core.file_lock("x", timeout=0.3):
        pass


# ---------------------------------------------------------------- qr

def test_find_and_crop_qr():
    import qrcode
    from PIL import Image

    from krsafe import qr

    img = qrcode.make("https://example.com/qr?token=abc", box_size=8).convert("RGB")
    canvas = Image.new("RGB", (900, 700), "white")
    canvas.paste(img, (200, 150))
    buf = io.BytesIO()
    canvas.save(buf, format="PNG")
    found = qr.find_qr(buf.getvalue())
    assert found and found[0] == "https://example.com/qr?token=abc"
    assert qr.crop_qr(buf.getvalue(), found[1])[:4] == b"\x89PNG"


def test_numbers_and_remaining():
    from krsafe import qr

    lines = qr.focus("메뉴\nQR 코드로 로그인\n87\n남은 시간 02:41")
    assert qr.numbers(lines) == ["87"] and qr.remaining(lines) == "02:41"
    assert qr.numbers(["1", "2", "3"]) == []


# ---------------------------------------------------------------- cron / display / session

def test_cron_merge_and_min_interval():
    from krsafe import cron

    entry = cron.line(5, command="krsafe")
    assert entry.startswith("*/20 ") and cron.TAG in entry
    merged = cron.merge("0 1 * * * backup\n" + entry + "\n", None)
    assert merged == "0 1 * * * backup\n"


def test_chrome_never_opens_debugging_port(tmp_path):
    from krsafe import display

    args = display.chrome_args("chrome", tmp_path, headless=False)
    assert "--remote-debugging-pipe" in args
    assert not any(a.startswith("--remote-debugging-port") for a in args)


def test_alive_never_targets_group_or_init():
    from krsafe import session

    assert not session._alive(0) and not session._alive(1) and not session._alive(None) and not session._alive("x")
    assert session._alive(os.getpid())


def test_public_session_info_hides_token():
    import time

    from krsafe import session

    data = {"ws": "ws://127.0.0.1:1/devtools/browser/SECRET", "expires_at": time.time() + 90, "pid": 1}
    assert "SECRET" not in json.dumps(session.public(data))


def test_cli_has_no_cookie_export():
    from krsafe import cli

    commands = cli.build_parser()._subparsers._group_actions[0].choices
    assert "cookies" not in commands and "cookies-import" not in commands
    assert {"login", "wait", "status", "session", "logout", "log", "wipe", "enable"} <= set(commands)
