"""게이트가 크롬으로 보내지 않는 명령, 그리고 에이전트에게 넘기기 전에 지우는 값.

목표는 '로그인된 브라우저로 일은 하되, 쿠키를 통째로 빼 가지는 못하게' 하는 것이다.
Playwright의 context.cookies(), storage_state() 같은 쉬운 쿠키 추출은 여기서 막힌다.
페이지 자바스크립트로 읽히는 쿠키(document.cookie, HttpOnly가 아닌 것)는 막을 수 없다.
"""
from __future__ import annotations

# 크롬에 보내지 않는 CDP 명령
BLOCKED = {
    # 쿠키를 통째로 읽는 명령
    "Storage.getCookies": "쿠키 일괄 조회",
    "Network.getAllCookies": "쿠키 일괄 조회",
    "Network.getCookies": "쿠키 조회",
    # 브라우저를 끄거나 망가뜨리는 명령 (끄기는 `krsafe session stop`으로만)
    "Browser.close": "브라우저 종료",
    "Browser.crash": "브라우저 강제 종료",
    "Browser.crashGpuProcess": "브라우저 강제 종료",
    # 새 출입구를 여는 명령
    "Tethering.bind": "포트 열기",
    "Target.exposeDevToolsProtocol": "페이지에 디버깅 권한 노출",
    "Target.setRemoteLocations": "원격 디버깅 위치 추가",
}

# 응답·이벤트에서 지우는 키 (쿠키 값이 그대로 담기는 곳)
DROP_KEYS = {
    "associatedCookies", "blockedCookies", "exemptedCookies", "cookiePartitionKey",
    "headersText", "requestHeadersText",
}
DROP_HEADERS = {"cookie", "set-cookie", "set-cookie2"}
HEADER_KEYS = {"headers", "requestHeaders"}


def blocked_reason(method: str | None) -> str | None:
    return BLOCKED.get(method or "")


def scrub(value):
    """중첩된 dict/list 안의 쿠키 헤더와 쿠키 목록을 지운다. 원본은 바꾸지 않는다."""
    if isinstance(value, dict):
        out = {}
        for key, item in value.items():
            if key in DROP_KEYS:
                continue
            if key in HEADER_KEYS and isinstance(item, dict):
                out[key] = {k: v for k, v in item.items() if k.lower() not in DROP_HEADERS}
            elif key in HEADER_KEYS and isinstance(item, list):  # Fetch 도메인은 [{name, value}] 형식
                out[key] = [h for h in item if not (isinstance(h, dict) and str(h.get("name", "")).lower() in DROP_HEADERS)]
            else:
                out[key] = scrub(item)
        return out
    if isinstance(value, list):
        return [scrub(v) for v in value]
    return value


def needs_scrub(method: str | None) -> bool:
    return bool(method) and method.split(".", 1)[0] in {"Network", "Fetch", "Audits"}


def origin_allowed(origin: str | None) -> bool:
    """웹 페이지(브라우저)에서 온 접속은 항상 Origin 헤더가 붙는다. 그런 접속은 받지 않는다."""
    return not origin
