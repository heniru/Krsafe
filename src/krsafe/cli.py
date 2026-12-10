"""krsafe: 지인용 한국 서비스 QR 로그인 명령줄 도구."""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

from . import __version__, cron, display, services, session, skill
from .core import Emitter, audit, home, read_audit, read_json, subdir

TERMINAL = {"logged_in", "already_logged_in", "timeout", "error"}
STATUS_WORDS = {"ok": "로그인됨", "logged_out": "로그아웃됨", "expired": "만료됨", "unknown": "확인 불가", "never": "기록 없음"}


def _json_mode(args) -> bool:
    return bool(getattr(args, "json", False)) or not sys.stdout.isatty()


def _print(value) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=2))


def _service(args, registry):
    if getattr(args, "url", None):
        try:
            return services.adhoc(args.url)
        except ValueError as exc:
            raise SystemExit(str(exc))
    if not args.service:
        raise SystemExit("서비스 이름이나 --url 을 주세요.")
    if args.service not in registry:
        raise SystemExit(f"모르는 서비스: {args.service}. 사용 가능: {', '.join(registry)} (또는 --url)")
    service = registry[args.service]
    if not services.enabled(service):
        raise SystemExit(
            f"{service.label}은(는) 본인인증·행정 서비스라 기본으로 꺼 두었습니다. "
            f"계정 주인이 직접 `krsafe enable {service.name}` 을 실행해야 쓸 수 있습니다."
        )
    return service


# ---------------------------------------------------------------- login / wait

def _run_file(name: str, ext: str) -> Path:
    return subdir("run") / f"{name}.{ext}"


def _read_events(name: str) -> list[dict]:
    try:
        lines = _run_file(name, "jsonl").read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    out = []
    for line in lines:
        try:
            out.append(json.loads(line))
        except ValueError:
            pass
    return out


def _worker_alive(name: str) -> bool:
    return session._alive(read_json(_run_file(name, "pid"), {}).get("pid"))


def _follow(name: str, timeout: float, as_json: bool) -> int:
    """백그라운드 로그인의 새 이벤트를 출력한다. 새 이벤트가 오거나 끝나면 바로 돌아온다."""
    cursor_file = _run_file(name, "cursor")
    cursor = read_json(cursor_file, {}).get("n", 0)
    out = Emitter(as_json)
    deadline = time.time() + timeout
    while True:
        events = _read_events(name)
        if events[cursor:]:
            time.sleep(0.4)  # 연달아 오는 이벤트를 한 번에 묶는다
            events = _read_events(name)
            last = None
            for record in events[cursor:]:
                record = dict(record)
                kind = record.pop("event")
                out(kind, **record)
                if kind in TERMINAL:
                    last = {"event": kind, **record}
            cursor_file.write_text(json.dumps({"n": len(events)}))
            if last is None:
                return 0
            if last["event"] == "logged_in":
                return 0 if last.get("verified", True) else 3
            return {"already_logged_in": 0, "timeout": 2, "error": 1}[last["event"]]
        if not _worker_alive(name):
            out("error", service=name, message="로그인 작업이 실행 중이 아닙니다. `krsafe login` 을 다시 실행하세요.")
            return 1
        if time.time() >= deadline:
            out("pending", service=name, message="아직 변화가 없습니다. `krsafe wait` 를 다시 실행하세요.")
            return 0
        time.sleep(0.5)


def cmd_login(args) -> int:
    from . import flow

    registry = services.load()
    service = _service(args, registry)
    as_json = _json_mode(args)
    out_dir = Path(args.out).expanduser() if args.out else None
    timeout = max(30, min(int(args.timeout), 600))

    if args.detach:
        _run_file(service.name, "jsonl").write_text("")
        _run_file(service.name, "cursor").write_text(json.dumps({"n": 0}))
        command = [sys.executable, "-m", "krsafe", "login", service.name if service.name != "custom" else "",
                   "--worker", "--timeout", str(timeout)]
        command = [c for c in command if c != ""]
        for flag, value in (("--url", args.url), ("--out", args.out)):
            if value:
                command += [flag, value]
        if args.force:
            command.append("--force")
        proc = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=open(home() / "login.log", "ab"), start_new_session=True)
        _run_file(service.name, "pid").write_text(json.dumps({"pid": proc.pid}))
        return _follow(service.name, 60, as_json)

    emit = Emitter(as_json and not args.worker, log=_run_file(service.name, "jsonl") if args.worker else None)
    if args.worker:
        emit.as_json, emit.sink = True, open(os.devnull, "w")
    try:
        with session.connect(minutes=timeout / 60 + 5) as (browser, context):
            return flow.login(browser, context, service, emit, timeout=timeout, out=out_dir, force=args.force)
    except (session.SessionError, TimeoutError) as exc:
        emit("error", service=service.name, label=service.label, message=str(exc))
        return 1


def cmd_wait(args) -> int:
    return _follow(args.service, max(5, min(args.timeout, 600)), _json_mode(args))


# ---------------------------------------------------------------- services / status / keepalive

def cmd_services(args) -> int:
    registry = services.load()
    rows = [{"name": s.name, "label": s.label, "app": s.app, "note": s.note,
             "enabled": services.enabled(s)} for s in registry.values()]
    if _json_mode(args):
        _print(rows)
        return 0
    for r in rows:
        flag = "" if r["enabled"] else "  [꺼짐: krsafe enable " + r["name"] + "]"
        print(f"{r['name']:17} {r['label']}{flag}\n{'':18}스캔: {r['app']}\n{'':18}참고: {r['note']}")
    return 0


def cmd_status(args) -> int:
    from . import flow

    registry = services.load()
    meta = read_json(flow.meta_path(), {})
    names = args.services or [n for n in registry if meta.get(n)] or [n for n in registry if services.enabled(registry[n])]
    unknown = [n for n in names if n not in registry]
    if unknown:
        raise SystemExit(f"모르는 서비스: {', '.join(unknown)}")
    if args.offline:
        rows = [{"service": n, "label": registry[n].label, **meta.get(n, {"status": "never"})} for n in names]
    else:
        rows = []
        with session.connect() as (browser, context):
            for n in names:
                state = flow.check(context, registry[n])
                status = {True: "ok", False: "logged_out", None: "unknown"}[state]
                rows.append({"service": n, "label": registry[n].label, "status": status,
                             "logged_in_at": meta.get(n, {}).get("logged_in_at")})
            flow.persist(browser)
    if _json_mode(args):
        _print(rows)
    else:
        for row in rows:
            print(f"{row['label']:10} {STATUS_WORDS.get(row.get('status'), row.get('status'))}")
    return 0


def cmd_keepalive(args) -> int:
    from . import flow

    if args.uninstall:
        cron.apply(None)
        audit("keepalive_schedule", on=False)
        print("세션 유지 예약을 해제했습니다.")
        return 0
    if args.install:
        entry = cron.line(args.interval)
        cron.apply(entry)
        audit("keepalive_schedule", on=True, interval=max(cron.MIN_INTERVAL, args.interval))
        print(f"세션 유지를 예약했습니다 ({max(cron.MIN_INTERVAL, args.interval)}분마다). 해제: krsafe keepalive --uninstall")
        return 0
    with session.connect() as (browser, context):
        rows = flow.keepalive(browser, context, list(services.load().values()))
    print(json.dumps({"at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "results": rows}, ensure_ascii=False), flush=True)
    return 4 if any(r["status"] == "expired" for r in rows) else 0  # 4: 다시 로그인할 서비스가 있다


def cmd_logout(args) -> int:
    from . import flow

    registry = services.load()
    service = registry.get(args.service) or _service(args, registry)
    with session.connect() as (browser, _context):
        removed = flow.logout(browser, service)
    print(f"{service.label}: 이 브라우저의 로그인 쿠키 {removed}개를 지웠습니다.")
    return 0


# ---------------------------------------------------------------- session

def cmd_session(args) -> int:
    if args.action == "start":
        try:
            data = session.start(args.minutes, args.idle, headless=True if args.headless else None)
        except session.SessionError as exc:
            raise SystemExit(str(exc))
        _print(session.public(data))
    elif args.action == "stop":
        print("브라우저를 종료했습니다." if session.stop() else "실행 중인 브라우저가 없습니다.")
    elif args.action == "url":
        data = session.info()
        if not data:
            raise SystemExit("실행 중인 세션이 없습니다. `krsafe session start` 를 먼저 실행하세요.")
        audit("session_url_read")
        print(data["ws"])  # 스크립트에서 쓰는 값. 대화창·파일·로그에 옮겨 적지 않는다
    else:
        _print(session.public(session.info()))
    return 0


# ---------------------------------------------------------------- enable / log / wipe

def cmd_enable(args, on: bool) -> int:
    registry = services.load()
    if args.service not in registry:
        raise SystemExit(f"모르는 서비스: {args.service}")
    service = registry[args.service]
    if not service.sensitive:
        print(f"{service.label}은(는) 원래 켜져 있습니다.")
        return 0
    if on and sys.stdin.isatty() and not args.yes:
        answer = input(f"{service.label} 로그인을 켭니다. 에이전트가 이 계정으로 민원 등을 처리할 수 있게 됩니다. 계속할까요? [y/N] ")
        if answer.strip().lower() not in ("y", "yes", "예", "ㅛ"):
            print("취소했습니다.")
            return 1
    services.set_enabled(service.name, on)
    audit("enable" if on else "disable", service=service.name)
    print(f"{service.label}: {'켰습니다' if on else '껐습니다'}.")
    return 0


def cmd_log(args) -> int:
    rows = read_audit(args.lines)
    if _json_mode(args):
        _print(rows)
        return 0
    for r in rows:
        rest = {k: v for k, v in r.items() if k not in ("at", "action")}
        print(f"{r['at']}  {r['action']:18} {json.dumps(rest, ensure_ascii=False) if rest else ''}")
    return 0


def cmd_wipe(args) -> int:
    if not args.yes:
        if not sys.stdin.isatty():
            raise SystemExit("모든 로그인 정보를 지우려면 `krsafe wipe --yes` 를 실행하세요.")
        if input("이 컴퓨터의 krsafe 로그인 정보·프로필·기록을 모두 지웁니다. 계속할까요? [y/N] ").strip().lower() not in ("y", "yes", "예"):
            print("취소했습니다.")
            return 1
    root = home()
    session.stop()
    try:
        if cron.installed():
            cron.apply(None)
    except Exception:
        pass
    shutil.rmtree(root, ignore_errors=True)
    print(f"지웠습니다: {root}")
    return 0


# ---------------------------------------------------------------- setup / doctor

def _korean_font() -> bool:
    if not shutil.which("fc-list"):
        return False
    return bool(subprocess.run(["fc-list", ":lang=ko"], capture_output=True, text=True).stdout.strip())


def doctor() -> dict:
    binary = display.find_browser()
    report = {
        "version": __version__,
        "home": str(home()),
        "browser": binary,
        "session": session.public(session.info()),
        "skill": str(skill.target()) if skill.target().exists() else None,
        "keepalive_scheduled": bool(cron.installed()),
    }
    problems = []
    if not binary:
        problems.append("브라우저 없음: `krsafe setup`")
    if sys.platform.startswith("linux"):
        report["display"] = os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")
        report["xvfb"] = shutil.which("Xvfb")
        report["korean_font"] = _korean_font()
        if not report["display"] and not report["xvfb"]:
            problems.append("화면도 Xvfb도 없음 (네이버·쿠팡은 헤드리스를 차단): 사용자 승인 후 `sudo apt-get install -y xvfb`")
        if not report["korean_font"]:
            problems.append("한글 글꼴 없음 (캡처 글자가 깨짐): 사용자 승인 후 `sudo apt-get install -y fonts-noto-cjk`")
    report["problems"] = problems
    return report


def cmd_setup(args) -> int:
    if not display.find_browser():
        command = [sys.executable, "-m", "playwright", "install", "chromium"]
        print("브라우저(Chromium)를 내려받습니다...", flush=True)
        subprocess.run(command, check=False)
    state, path = skill.install()
    print(f"skill: {path} ({state})")
    _print(doctor())
    return 0


# ---------------------------------------------------------------- parser

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="krsafe", description="지인용 한국 서비스 QR 로그인 (디버깅 포트 없음, 쿠키 내보내기 없음)")
    parser.add_argument("--version", action="version", version=f"krsafe {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    def add(name, func, help_text):
        p = sub.add_parser(name, help=help_text)
        p.add_argument("--json", action="store_true", help="JSON으로 출력")
        p.set_defaults(func=func)
        return p

    add("services", cmd_services, "지원 서비스 목록")

    p = add("login", cmd_login, "QR 로그인")
    p.add_argument("service", nargs="?", default="custom")
    p.add_argument("--url", help="목록에 없는 사이트의 https 로그인 주소")
    p.add_argument("--timeout", type=int, default=180, help="기다릴 최대 초 (30~600)")
    p.add_argument("--out", help="QR 이미지를 저장할 폴더 (로그인이 끝나면 지워짐)")
    p.add_argument("--force", action="store_true", help="이미 로그인돼 있어도 QR을 다시 띄움")
    p.add_argument("--detach", action="store_true", help="첫 QR이 나오면 바로 돌아옴 (에이전트용)")
    p.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)

    p = add("wait", cmd_wait, "--detach 로 시작한 로그인의 다음 변화를 기다림")
    p.add_argument("service")
    p.add_argument("--timeout", type=int, default=60)

    p = add("status", cmd_status, "로그인 상태")
    p.add_argument("services", nargs="*")
    p.add_argument("--offline", action="store_true", help="브라우저를 띄우지 않고 마지막 기록만")

    p = add("keepalive", cmd_keepalive, "로그인해 둔 서비스를 방문해 세션 연장")
    p.add_argument("--install", action="store_true", help="crontab에 예약 (기본 30분마다)")
    p.add_argument("--uninstall", action="store_true", help="예약 해제")
    p.add_argument("--interval", type=int, default=30, help=f"예약 간격(분), 최소 {cron.MIN_INTERVAL}")

    p = add("logout", cmd_logout, "이 브라우저에서 서비스 로그인 쿠키 삭제")
    p.add_argument("service")

    p = add("session", cmd_session, "로그인된 브라우저를 다른 도구에서 쓸 시간제한 세션")
    p.add_argument("action", choices=["start", "stop", "status", "url"])
    p.add_argument("--minutes", type=float, default=30, help=f"최대 사용 시간(분), 최대 {session.MAX_MINUTES}")
    p.add_argument("--idle", type=float, default=10, help="아무도 안 쓰면 끌 시간(분)")
    p.add_argument("--headless", action="store_true")

    p = add("enable", lambda a: cmd_enable(a, True), "기본으로 꺼 둔 민감 서비스(정부24)를 켬")
    p.add_argument("service")
    p.add_argument("--yes", action="store_true")
    p = add("disable", lambda a: cmd_enable(a, False), "민감 서비스를 다시 끔")
    p.add_argument("service")
    p.add_argument("--yes", action="store_true")

    p = add("log", cmd_log, "감사 기록 보기 (무슨 일이 언제 있었는지)")
    p.add_argument("-n", "--lines", type=int, default=30)

    p = add("wipe", cmd_wipe, "로그인 정보·프로필·기록 전부 삭제")
    p.add_argument("--yes", action="store_true")

    add("setup", cmd_setup, "브라우저·에이전트 스킬 설치")
    add("doctor", lambda a: (_print(doctor()), 0)[1], "환경 점검")

    p = sub.add_parser("_daemon", help=argparse.SUPPRESS)
    p.add_argument("--minutes", type=float, required=True)
    p.add_argument("--idle", type=float, required=True)
    p.add_argument("--headless", action="store_true")
    p.set_defaults(func=lambda a: __import__("krsafe.daemon", fromlist=["run"]).run(a.minutes, a.idle, a.headless))
    return parser


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return int(args.func(args) or 0)
    except KeyboardInterrupt:
        return 130
    except (session.SessionError, TimeoutError) as exc:
        print(f"오류: {exc}", file=sys.stderr)
        return 1
