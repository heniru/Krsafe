"""실제 크롬으로 게이트를 띄워 보는 통합 테스트. 크롬이 없으면 건너뛴다."""
import http.server
import threading

import pytest

from krsafe import display

pytestmark = pytest.mark.skipif(display.find_browser() is None, reason="크롬 없음")


class _Site(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Set-Cookie", "SID=secret-value; HttpOnly; Path=/")
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(b"<html><body>hello</body></html>")

    def log_message(self, *args):
        pass


@pytest.fixture
def site():
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Site)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


def test_gate_end_to_end(tmp_path, monkeypatch, site):
    monkeypatch.setenv("KRSAFE_HOME", str(tmp_path / "home"))
    from websockets.sync.client import connect as ws_connect

    from krsafe import core, session

    data = session.start(2, 1, headless=True)
    try:
        assert "/devtools/browser/" in data["ws"]
        with session.connect() as (browser, context):
            page = context.new_page()
            seen = []
            page.on("request", lambda r: seen.append(r))
            page.goto(site + "/a")
            page.goto(site + "/b")
            assert page.inner_text("body") == "hello"
            assert "cookie" not in {k.lower() for k in seen[-1].all_headers()}
            with pytest.raises(Exception, match="차단된 명령"):
                context.cookies()
            with pytest.raises(Exception, match="차단된 명령"):
                browser.new_browser_cdp_session().send("Network.getAllCookies")
            page.close()

        for url, headers in ((data["ws"][:-4] + "xxxx", None), (data["ws"], {"Origin": "https://evil.example"})):
            with pytest.raises(Exception):
                ws_connect(url, additional_headers=headers).close()
    finally:
        assert session.stop()
    actions = [r["action"] for r in core.read_audit(100)]
    assert "gate_blocked" in actions and "gate_rejected" in actions and actions[-1] == "session_stop"
    assert session.info() is None
