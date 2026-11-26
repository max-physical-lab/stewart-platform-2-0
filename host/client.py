"""A script's or an agent's end of the hub: a /ws client of `host.server --machine emu|real:<dev>` with a plain synchronous API.

    uv run python -m host.client [--url http://127.0.0.1:8710] hello | frame | watch [secs] | wait <state> | power <action>
                                 | mode <name> | run <script> [key=value …] [--record NAME]

The server's one process owns the machine; this is one more page of it (host/reallive.py): everyone watches, and the hub's lease
(hwc.serve.lease) says who commands. `claim()` takes the lease and renews it every RENEW s (the lease lapses after 5 s of silence);
a command is refused with `Refused` (its words are the server's) unless this client leads. A success has no reply on the wire, so a
command waits for what it is for (`power` its state; the others a short settle for a refusal) and raises `Refused` when one comes.

The socket is read by a thread of its own (an asyncio loop): `frame()` is the latest one, `wait()` and `wait_for()` look at the frames
as they come, and a fatal error from the server (its host died) raises in whatever is waiting."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import threading
import time
from collections.abc import Callable

import aiohttp

from .policy import CERTIFY_S

RENEW = 1.0  # s between claims that keep the lease (hwc.serve.lease.LEASE is 5)
START = 2 * CERTIFY_S + 15.0  # s a script may take to start: its two certifications (the server refuses past that) and the first frame
SETTLE = 0.7  # s a command waits for a refusal when nothing else says it went (a power action's REPLY_TIMEOUT is 0.5)
EXPECT = {"enable": "on", "stop": "stopped"}  # the machine state a power action ends in (host/wire.py STATES)


class Refused(Exception):
    """The server refused a command (`re`: its type); the message is the server's."""

    def __init__(self, re: str | None, message: str):
        super().__init__(message)
        self.re, self.message = re, message


class Client:
    def __init__(self, url: str = "http://127.0.0.1:8710", timeout: float = 30.0):
        self._cv = threading.Condition()
        self.hello_msg: dict | None = None
        self.you: int | None = None
        self.fatal: str | None = None
        self.lost: str | None = None  # why the lease is gone (renewal refused), once it is
        self._frame: dict | None = None
        self._seq = 0
        self._refused: list[dict] = []
        self.recorded: list[dict] = []  # the server's `recorded` messages: a recording written
        self._closed = False
        self._renewing = None
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._loop.run_forever, name="hwc-client", daemon=True)
        self._thread.start()
        try:
            self._call(self._connect(url.rstrip("/") + "/ws"), timeout)
            if not self._wait(lambda: self.hello_msg is not None, timeout, "the server's hello"):
                raise TimeoutError(f"no hello from {url} within {timeout:g} s")
        except BaseException:
            self.close()
            raise

    # ---- the socket ----
    def _call(self, coro, timeout: float = 5.0):
        return asyncio.run_coroutine_threadsafe(coro, self._loop).result(timeout)

    async def _connect(self, url: str) -> None:
        self._session = aiohttp.ClientSession()
        self._ws = await self._session.ws_connect(url, max_msg_size=0)
        self._reader = asyncio.ensure_future(self._read())

    async def _read(self) -> None:
        try:
            async for m in self._ws:
                if m.type == aiohttp.WSMsgType.TEXT:
                    self._take(json.loads(m.data))
        finally:
            with self._cv:
                self._closed = True
                self._cv.notify_all()

    def _take(self, m: dict) -> None:
        with self._cv:
            kind = m.get("type")
            if kind == "hello":
                self.hello_msg, self.you = m, m.get("you")
            elif kind == "frame":
                self._frame, self._seq = m, self._seq + 1
            elif kind == "refused":
                self._refused.append(m)
            elif kind == "recorded":
                self.recorded.append(m)
            elif kind == "error" and m.get("fatal"):
                self.fatal = m.get("message", "fatal")
            self._cv.notify_all()

    def _wait(self, pred: Callable[[], bool], timeout: float, what: str = "") -> bool:
        """Until `pred()` (under the lock), True; False after `timeout` s. A fatal server error or a closed socket raises."""
        end = time.monotonic() + timeout
        with self._cv:
            while not pred():
                if self.fatal is not None:
                    raise RuntimeError(f"the server's host is gone: {self.fatal}")
                if self._closed:
                    raise ConnectionError(f"the connection closed{f' while waiting for {what}' if what else ''}")
                if (left := end - time.monotonic()) <= 0:
                    return False
                self._cv.wait(left)
        return True

    # ---- what the machine says ----
    def hello(self) -> dict:
        assert self.hello_msg is not None
        return self.hello_msg

    def frame(self, fresh: bool = False, timeout: float = 5.0) -> dict:
        """The latest frame; `fresh`: the next one to come."""
        with self._cv:
            seq = self._seq
        if not self._wait(lambda: self._frame is not None and (not fresh or self._seq > seq), timeout, "a frame"):
            raise TimeoutError(f"no frame within {timeout:g} s")
        assert self._frame is not None
        return self._frame

    def wait_for(self, pred: Callable[[dict], bool], timeout: float = 20.0) -> bool:
        """Until `pred(frame)` holds on a frame (the latest one counts); False after `timeout` s."""
        return self._wait(lambda: self._frame is not None and pred(self._frame), timeout, "a frame")

    def wait(self, state: str | tuple, timeout: float = 20.0) -> bool:
        """Until the machine's power state is `state` (a name or a tuple of them); False after `timeout` s."""
        want = (state,) if isinstance(state, str) else state
        return self.wait_for(lambda f: f["host"]["power"]["state"] in want, timeout)

    # ---- what it is told ----
    def claim(self, timeout: float = 5.0) -> None:
        """Take the lease and keep it (renewed every RENEW s) until `close()`. Refused: another page holds it."""
        self.command({"type": "claim"}, until=lambda: self._frame is not None and self._frame.get("driver") == self.you, timeout=timeout)
        if self._renewing is None:
            self._renewing = asyncio.run_coroutine_threadsafe(self._renew(), self._loop)

    async def _renew(self) -> None:
        while True:
            await asyncio.sleep(RENEW)
            with self._cv:
                mark = len(self._refused)
            await self._ws.send_str(json.dumps({"type": "claim"}))
            await asyncio.sleep(0.3)
            with self._cv:
                if (r := next((m for m in self._refused[mark:] if m.get("re") == "claim"), None)) is not None:
                    self.lost = r.get("message", "the lease is gone")
                    self._cv.notify_all()
                    return

    def command(self, msg: dict, until: Callable[[], bool] | None = None, timeout: float = 5.0) -> None:
        """Send `msg`; `Refused` if the server says no. With `until`: return once it holds (TimeoutError after `timeout` s); without,
        after SETTLE s with no refusal."""
        if self.lost is not None:
            raise Refused(msg.get("type"), f"the lease was lost: {self.lost}")
        with self._cv:
            mark = len(self._refused)

        def refusal() -> dict | None:
            return next((m for m in self._refused[mark:] if m.get("re") == msg.get("type")), None)

        self._call(self._ws.send_str(json.dumps(msg)))
        done = self._wait(lambda: refusal() is not None or (until is not None and until()), timeout if until else SETTLE, "an answer")
        with self._cv:
            if (r := refusal()) is not None:
                raise Refused(r.get("re"), r.get("message", "refused"))
        if until is not None and not done:
            raise TimeoutError(f"{msg} did not take effect within {timeout:g} s")

    def power(self, action: str, timeout: float = 5.0, **fields) -> None:
        state = EXPECT.get(action)
        until = None if state is None else (lambda: self._frame is not None and self._frame["host"]["power"]["state"] == state)
        self.command({"type": "power", "action": action, **fields}, until, timeout)

    def mode(self, name: str) -> None:
        self.command({"type": "mode", "mode": name})

    def _script_up(self) -> bool:
        return self._frame is not None and self._frame["host"]["script"] is not None

    def script(self, name: str, timeout: float = START, **params) -> None:
        """Start a script (host/realscripts.py); it runs until its end, `stop_script()`, a Stop, or this client leaving."""
        self.command({"type": "script", "name": name, **params}, self._script_up, timeout)

    def stop_script(self) -> None:
        self.command({"type": "stopScript"})

    def record(self, name: str, script: str, timeout: float = START, **params) -> None:
        """Run `script` and record it (host/realrecord.py) as design/out/runs/<name>.json."""
        self.command({"type": "record", "name": name, "script": script, **params}, self._script_up, timeout)

    def wait_recorded(self, name: str, timeout: float = 60.0) -> dict:
        """The server's word that recording `name` is written ({name, path, samples, ended}); TimeoutError after `timeout` s."""
        if not self._wait(lambda: any(m["name"] == name for m in self.recorded), timeout, "the recording"):
            raise TimeoutError(f"recording {name} not written within {timeout:g} s")
        return next(m for m in self.recorded if m["name"] == name)

    def close(self) -> None:
        if self._renewing is not None:
            self._renewing.cancel()
        ws = getattr(self, "_ws", None)
        try:
            if ws is not None and not ws.closed:
                self._call(ws.close())
            if getattr(self, "_session", None) is not None:
                self._call(self._session.close())
        except Exception:  # noqa: BLE001 — (closing a socket that is already gone)
            pass
        self._loop.call_soon_threadsafe(self._loop.stop)
        self._thread.join(3.0)

    def __enter__(self) -> Client:
        return self

    def __exit__(self, *exc) -> None:
        self.close()


def _params(pairs: list[str]) -> dict:
    out = {}
    for p in pairs:
        k, _, v = p.partition("=")
        out[k] = float(v) if v.replace(".", "", 1).replace("-", "", 1).isdigit() else v
    return out


def _run(c: Client, args) -> None:
    c.claim()
    params = _params(args.params)
    if args.record:
        c.record(args.record, args.name, **params)
    else:
        c.script(args.name, **params)
    while not c.wait_for(lambda f: f["host"]["script"] is None, 1.0):
        s = c.frame()["host"]["script"]
        if s is not None:
            print(json.dumps(s), flush=True)
    print(json.dumps({"done": args.name, **({"recorded": c.wait_recorded(args.record)} if args.record else {})}))


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("--url", default="http://127.0.0.1:8710")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("hello")
    sub.add_parser("frame")
    sub.add_parser("watch").add_argument("secs", nargs="?", type=float, default=10.0)
    w = sub.add_parser("wait")
    w.add_argument("state")
    w.add_argument("--timeout", type=float, default=20.0)
    p = sub.add_parser("power")
    p.add_argument("action")
    p.add_argument("--force", action="store_true")
    sub.add_parser("mode").add_argument("name")
    r = sub.add_parser("run")
    r.add_argument("name")
    r.add_argument("params", nargs="*", help="key=value, e.g. scale=0.25 secs=6 taper=1")
    r.add_argument("--record", metavar="NAME", help="record the run as design/out/runs/NAME.json")
    args = ap.parse_args(argv)
    try:
        with Client(args.url) as c:
            if args.cmd == "hello":
                print(json.dumps(c.hello()))
            elif args.cmd == "frame":
                print(json.dumps(c.frame()))
            elif args.cmd == "watch":
                end = time.monotonic() + args.secs
                while time.monotonic() < end:
                    f = c.frame(fresh=True)
                    print(json.dumps({"t": f["t"], "power": f["host"]["power"]["state"], "pose": f["host"]["pose"], "driver": f["driver"]}))
                    time.sleep(1.0)
            elif args.cmd == "wait":
                sys.exit(0 if c.wait(args.state, args.timeout) else f"not {args.state} within {args.timeout:g} s")
            else:
                c.claim()
                if args.cmd == "power":
                    c.power(args.action, **({"force": True} if args.force else {}))
                elif args.cmd == "mode":
                    c.mode(args.name)
                else:
                    _run(c, args)
    except (Refused, TimeoutError, ConnectionError, RuntimeError, aiohttp.ClientError) as e:
        sys.exit(f"{type(e).__name__}: {e}")


if __name__ == "__main__":
    main()
