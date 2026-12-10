"""게이트: 크롬을 파이프로 띄우고, 토큰이 있는 연결만 받아 크롬에 전달한다.

원본(muse-korea)과 가장 크게 다른 부분이다.
- 크롬 디버깅 포트를 열지 않는다. 크롬과는 파이프(--remote-debugging-pipe)로만 이야기한다.
- 바깥에는 127.0.0.1의 임의 포트 하나만 연다. 주소에 32바이트 무작위 토큰이 있어야 붙을 수 있고,
  Origin 헤더가 붙은 접속(웹 페이지에서 온 접속)은 받지 않는다.
- 쿠키 일괄 조회·브라우저 종료 같은 명령은 크롬에 보내지 않는다 (guard.BLOCKED).
- 이벤트에 실려 오는 쿠키 헤더는 지운 뒤 넘긴다.
- 정해진 시간이 지나거나 아무도 안 쓰면 스스로 꺼진다.
"""
from __future__ import annotations

import asyncio
import fcntl
import json
import os
import secrets
import signal
import subprocess
import sys
import time

from . import display, guard, services, statefile
from .core import audit, hold_lock, home, now, remove, subdir, write_json

SAVE_EVERY = 60  # 초. 쿠키 저장본을 주기적으로 갱신한다


def session_path():
    return home() / "session.json"


class GateError(RuntimeError):
    pass


class Client:
    def __init__(self, ws, number: int):
        self.ws = ws
        self.number = number
        self.root: str | None = None
        self.sessions: set[str] = set()
        self.alive = True
        self.queue: asyncio.Queue = asyncio.Queue()


class PipeReader(asyncio.Protocol):
    def __init__(self, gate: "Gate"):
        self.gate = gate
        self.buf = b""

    def data_received(self, data: bytes) -> None:
        self.buf += data
        while b"\0" in self.buf:
            part, self.buf = self.buf.split(b"\0", 1)
            if part:
                try:
                    self.gate.on_chrome(json.loads(part))
                except ValueError:
                    continue

    def connection_lost(self, exc) -> None:
        self.gate.stop.set()
        self.gate.stop_reason = self.gate.stop_reason or "browser_exited"


class Gate:
    def __init__(self, token: str, domains: list[str]):
        self.token = token
        self.domains = domains
        self.writer = None
        self.next_id = 1
        self.pending: dict[int, tuple] = {}
        self.owner: dict[str, Client] = {}
        self.clients: set[Client] = set()
        self.count = 0
        self.last_activity = time.time()
        self.stop = asyncio.Event()
        self.stop_reason = ""

    # ------------------------------------------------------------ 크롬 쪽

    def _id(self) -> int:
        self.next_id += 1
        return self.next_id

    def write(self, msg: dict) -> None:
        self.writer.write(json.dumps(msg, ensure_ascii=False).encode("utf-8") + b"\0")

    async def call(self, method: str, params: dict | None = None, session: str | None = None, timeout: float = 15):
        gid = self._id()
        fut = asyncio.get_running_loop().create_future()
        self.pending[gid] = (None, None, method, fut)
        msg = {"id": gid, "method": method, "params": params or {}}
        if session:
            msg["sessionId"] = session
        self.write(msg)
        try:
            return await asyncio.wait_for(fut, timeout)
        finally:
            self.pending.pop(gid, None)

    def on_chrome(self, msg: dict) -> None:
        if "id" in msg:
            entry = self.pending.pop(msg["id"], None)
            if not entry:
                return
            client, orig, method, fut = entry
            if fut is not None:
                if not fut.done():
                    if "error" in msg:
                        fut.set_exception(GateError(msg["error"].get("message", "CDP 오류")))
                    else:
                        fut.set_result(msg.get("result", {}))
                return
            if not client.alive:
                return
            if method in ("Target.attachToTarget", "Target.attachToBrowserTarget"):
                sid = (msg.get("result") or {}).get("sessionId")
                if sid:
                    self._own(sid, client)
            if guard.needs_scrub(method):
                msg = guard.scrub(msg)
            msg["id"] = orig
            if msg.get("sessionId") == client.root:
                msg.pop("sessionId")
            client.queue.put_nowait(msg)
            return

        sid = msg.get("sessionId")
        if not sid:
            return  # 게이트 자신의 루트 세션 이벤트
        client = self.owner.get(sid)
        if client is None or not client.alive:
            return
        method = msg.get("method")
        params = msg.get("params") or {}
        if method == "Target.attachedToTarget" and params.get("sessionId"):
            self._own(params["sessionId"], client)
        elif method == "Target.detachedFromTarget" and params.get("sessionId"):
            self.owner.pop(params["sessionId"], None)
            client.sessions.discard(params["sessionId"])
        if guard.needs_scrub(method):
            msg = guard.scrub(msg)
        if sid == client.root:
            msg = {k: v for k, v in msg.items() if k != "sessionId"}
        client.queue.put_nowait(msg)

    def _own(self, sid: str, client: Client) -> None:
        self.owner[sid] = client
        client.sessions.add(sid)

    # ------------------------------------------------------------ 쿠키 저장본

    async def save_state(self) -> int:
        result = await self.call("Storage.getCookies")
        return statefile.save(result.get("cookies", []), self.domains)

    async def restore_state(self) -> int:
        present = (await self.call("Storage.getCookies")).get("cookies", [])
        done = 0
        for cookie in statefile.restorable(statefile.load(), present):
            try:  # 하나가 거부돼도 나머지는 넣는다
                await self.call("Storage.setCookies", {"cookies": [cookie]})
                done += 1
            except Exception:
                continue
        return done

    async def logout(self, domains: list[str]) -> int:
        cookies = (await self.call("Storage.getCookies")).get("cookies", [])
        gone = []
        for c in statefile.owned(cookies, domains):
            item = {k: c[k] for k in ("name", "path", "secure", "httpOnly", "sameSite", "partitionKey") if k in c}
            domain = c.get("domain", "")
            if domain.startswith("."):
                item["domain"] = domain
            else:  # 호스트 전용 쿠키는 domain 대신 url 로 지정해야 같은 쿠키로 덮인다
                scheme = "https" if c.get("secure") else "http"
                item["url"] = f"{scheme}://{domain}{c.get('path') or '/'}"
            gone.append({**item, "value": "", "expires": 1})
        if gone:
            await self.call("Storage.setCookies", {"cookies": gone})
        statefile.forget(domains)
        return len(gone)

    # ------------------------------------------------------------ 바깥 연결

    def check_request(self, connection, request):
        path = request.path or ""
        expected = f"/devtools/browser/{self.token}"
        if not secrets.compare_digest(path.encode(), expected.encode()):
            audit("gate_rejected", reason="토큰 불일치")
            return connection.respond(403, "forbidden\n")
        if not guard.origin_allowed(request.headers.get("Origin")):
            audit("gate_rejected", reason="웹 페이지에서 온 접속")
            return connection.respond(403, "forbidden\n")
        return None

    async def handler(self, ws) -> None:
        self.count += 1
        client = Client(ws, self.count)
        try:
            client.root = (await self.call("Target.attachToBrowserTarget"))["sessionId"]
        except Exception as exc:
            await ws.close(1011, f"attach failed: {exc}"[:100])
            return
        self._own(client.root, client)
        self.clients.add(client)
        self.last_activity = time.time()
        audit("gate_connect", client=client.number)
        sender = asyncio.create_task(self._sender(client))
        try:
            async for raw in ws:
                self.last_activity = time.time()
                try:
                    msg = json.loads(raw)
                except ValueError:
                    continue
                await self._from_client(client, msg)
        except Exception:
            pass
        finally:
            client.alive = False
            self.clients.discard(client)
            sender.cancel()
            await self._cleanup(client)
            self.last_activity = time.time()
            audit("gate_disconnect", client=client.number)

    async def _sender(self, client: Client) -> None:
        while True:
            msg = await client.queue.get()
            try:
                await client.ws.send(json.dumps(msg, ensure_ascii=False))
            except Exception:
                return

    def _reply(self, client: Client, msg: dict, **body) -> None:
        out = {"id": msg.get("id"), **body}
        if msg.get("sessionId"):
            out["sessionId"] = msg["sessionId"]
        client.queue.put_nowait(out)

    async def _from_client(self, client: Client, msg: dict) -> None:
        method = msg.get("method")
        sid = msg.get("sessionId")

        if method and method.startswith("KrSafe."):
            try:
                if method == "KrSafe.saveState":
                    result = {"saved": await self.save_state()}
                elif method == "KrSafe.logout":
                    domains = [d for d in (msg.get("params") or {}).get("domains", []) if isinstance(d, str)]
                    result = {"removed": await self.logout(domains)}
                elif method == "KrSafe.info":
                    result = {"expires_at": self.expires_at, "clients": len(self.clients)}
                else:
                    raise GateError("알 수 없는 명령")
                self._reply(client, msg, result=result)
            except Exception as exc:
                self._reply(client, msg, error={"code": -32000, "message": f"krsafe: {exc}"})
            return

        reason = guard.blocked_reason(method)
        if reason:
            audit("gate_blocked", client=client.number, method=method, reason=reason)
            self._reply(client, msg, error={"code": -32000, "message": f"krsafe: 차단된 명령입니다 ({method}: {reason})"})
            return

        if not sid:
            sid = client.root
        elif self.owner.get(sid) is not client:
            self._reply(client, msg, error={"code": -32001, "message": "krsafe: 이 연결의 세션이 아닙니다"})
            return

        gid = self._id()
        self.pending[gid] = (client, msg.get("id"), method, None)
        out = {**msg, "id": gid, "sessionId": sid}
        self.write(out)

    async def _cleanup(self, client: Client) -> None:
        """연결이 끊기면 그 연결이 붙어 있던 탭에서 모두 떨어진다. 다음 연결이 깨끗하게 시작한다."""
        for sid in [s for s in client.sessions if s != client.root]:
            try:
                await self.call("Target.detachFromTarget", {"sessionId": sid}, session=client.root, timeout=3)
            except Exception:
                pass
        if client.root:
            try:
                await self.call("Target.detachFromTarget", {"sessionId": client.root}, timeout=3)
            except Exception:
                pass
        for sid in list(client.sessions):
            self.owner.pop(sid, None)
        client.sessions.clear()
        for gid, entry in list(self.pending.items()):
            if entry[0] is client:
                self.pending.pop(gid, None)

    # ------------------------------------------------------------ 수명

    async def supervise(self, proc: subprocess.Popen, expires_at: float, idle: float) -> None:
        self.expires_at = expires_at
        last_save = time.time()
        while not self.stop.is_set():
            try:
                await asyncio.wait_for(self.stop.wait(), timeout=2)
            except asyncio.TimeoutError:
                pass
            t = time.time()
            if proc.poll() is not None:
                self.stop_reason = self.stop_reason or "browser_exited"
                break
            if t >= expires_at:
                self.stop_reason = "ttl"
                break
            if not self.clients and t - self.last_activity > idle:
                self.stop_reason = "idle"
                break
            if t - last_save > SAVE_EVERY:
                last_save = t
                try:
                    await self.save_state()
                except Exception:
                    pass


def _spawn_chrome(binary, profile, headless, env):
    r1, w1 = os.pipe()  # 게이트 -> 크롬 (크롬의 fd 3)
    r2, w2 = os.pipe()  # 크롬 -> 게이트 (크롬의 fd 4)

    def child_fds():
        a = fcntl.fcntl(r1, fcntl.F_DUPFD, 10)
        b = fcntl.fcntl(w2, fcntl.F_DUPFD, 10)
        os.dup2(a, 3)
        os.dup2(b, 4)

    log = open(home() / "browser.log", "ab")
    proc = subprocess.Popen(
        display.chrome_args(binary, profile, headless),
        stdin=subprocess.DEVNULL, stdout=log, stderr=log, env=env,
        preexec_fn=child_fds, close_fds=False, start_new_session=True,
    )
    os.close(r1)
    os.close(w2)
    return proc, w1, r2


async def _serve(proc, w_fd, r_fd, minutes: float, idle: float, headless: bool, xvfb) -> str:
    from websockets.asyncio.server import serve

    loop = asyncio.get_running_loop()
    domains = services.all_domains(services.load())
    token = secrets.token_urlsafe(32)
    gate = Gate(token, domains)
    gate.expires_at = time.time() + minutes * 60
    await loop.connect_read_pipe(lambda: PipeReader(gate), os.fdopen(r_fd, "rb", buffering=0))
    gate.writer, _ = await loop.connect_write_pipe(asyncio.Protocol, os.fdopen(w_fd, "wb", buffering=0))
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, lambda: (setattr(gate, "stop_reason", "stopped"), gate.stop.set()))

    version = await gate.call("Browser.getVersion", timeout=40)
    restored = await gate.restore_state()

    async with serve(gate.handler, "127.0.0.1", 0, process_request=gate.check_request,
                     max_size=2 ** 28, ping_interval=None, compression=None) as server:
        port = server.sockets[0].getsockname()[1]
        info = {
            "ws": f"ws://127.0.0.1:{port}/devtools/browser/{token}",
            "port": port, "pid": os.getpid(), "browser_pid": proc.pid,
            "xvfb_pid": xvfb.pid if xvfb else None,
            "started_at": now(), "expires_at": gate.expires_at, "idle_minutes": idle / 60,
            "headless": headless, "browser": version.get("product"),
        }
        write_json(session_path(), info)
        audit("session_start", minutes=minutes, idle_minutes=round(idle / 60, 1), restored=restored, headless=headless)
        try:
            await gate.supervise(proc, gate.expires_at, idle)
        finally:
            remove(session_path())  # 새 연결은 즉시 못 하게 먼저 지운다
            try:
                saved = await gate.save_state()
            except Exception:
                saved = None
            try:
                await gate.call("Browser.close", timeout=5)
            except Exception:
                pass
            audit("session_stop", reason=gate.stop_reason, saved=saved)
    return gate.stop_reason


def run(minutes: float, idle_minutes: float, headless: bool = False) -> int:
    """`krsafe _daemon` 의 본체. 브라우저 잠금을 쥔 채 게이트를 돌린다."""
    lock = hold_lock("browser")
    if lock is None:
        print("이미 다른 krsafe 브라우저가 실행 중입니다.", file=sys.stderr)
        return 3
    binary = display.find_browser()
    if not binary:
        print("Chrome/Chromium을 찾지 못했습니다. `krsafe setup` 을 먼저 실행하세요.", file=sys.stderr)
        return 1
    env = dict(os.environ)
    xvfb = None
    if not headless and not display.has_display():
        xvfb = display.start_xvfb(env)
        if xvfb is None:
            headless = True
            audit("warning", message="화면도 Xvfb도 없어 헤드리스로 실행 (네이버·쿠팡은 막힐 수 있음)")
    proc, w_fd, r_fd = _spawn_chrome(binary, subdir("profile"), headless, env)
    try:
        asyncio.run(_serve(proc, w_fd, r_fd, minutes, idle_minutes * 60, headless, xvfb))
    except Exception as exc:
        audit("session_error", message=str(exc).splitlines()[0][:200] if str(exc) else type(exc).__name__)
        print(f"게이트 오류: {exc}", file=sys.stderr)
        return 1
    finally:
        remove(session_path())
        try:
            proc.wait(timeout=8)
        except subprocess.TimeoutExpired:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
        if xvfb is not None:
            xvfb.terminate()
        lock.close()
    return 0
