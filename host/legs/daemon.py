"""The legs bench daemon: one process owns the machine (the G474, or the emulator) and talks to clients over two doors.

    uv run python -m host.legs.daemon --machine emu [--scale 0.25] [--port 8741] [--runs DIR]
    uv run python -m host.legs.daemon --machine real:/dev/cu.usbmodem11301 --bind <tailnet ip> [--port 8740]

  HTTP   GET / (the page), GET /api/status, POST /api/<verb> (start | pause | resume | stop | enable | release | trim | current; host/legs/ops.py)
  ctl    a directory: the shell client writes `cmd` (lines `<id> <verb> ...`), the daemon answers in `status.txt` (key=value lines)
         `lg <verb>` is `printf '%s %s\\n' "$id" "$*" > $CTL/cmd.tmp; mv $CTL/cmd.tmp $CTL/cmd`, then wait for `done=$id` in status.txt

Both doors feed the one Engine (host/legs/engine.py) on the one loop thread: HTTP handler threads queue the request and wait (3 s) for the loop
to answer. Defaults come from the environment (SP2_MACHINE, SP2_SCALE, SP2_PORT, SP2_BIND, SP2_RUNS, SP2_CTL). The page binds loopback unless told
(`--bind`): on the bench it is the tailnet address only. Every byte of the link (link-<stamp>.jsonl + .raw.N) and one run-<stamp>.jsonl per run go to --runs."""

from __future__ import annotations

import argparse
import json
import os
import queue
import signal
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from host import machsel, paths
from host.realconsole import Terminated, terminating
from host.realsession import Session

from . import ops
from .engine import HZ, Engine
from .looptime import LoopStats
from .page import PAGE

CTL_FILES = ("cmd", "cmd.tmp", "status.txt", "status.txt.tmp")  # what the daemon owns in the ctl directory (nothing else is touched)
ANSWER_TIMEOUT = 3.0  # s: how long an HTTP request waits for the loop


class Daemon:
    def __init__(self, engine: Engine, ctl_dir: str, bind: str = "127.0.0.1", port: int = 8740, hz: float = HZ):
        self.engine, self.ctl, self.hz = engine, ctl_dir, hz
        engine.loop = LoopStats(hz)  # the loop's period statistics at this rate (engine.snap, status.txt, each run's end line)
        self.reqs: queue.Queue = queue.Queue()  # the page's commands, executed by the loop
        self._stop = threading.Event()
        self._seq = -1
        os.makedirs(ctl_dir, exist_ok=True)
        for f in CTL_FILES:
            if os.path.exists(os.path.join(ctl_dir, f)):
                os.remove(os.path.join(ctl_dir, f))
        self.httpd = ThreadingHTTPServer((bind, port), _handler(self))
        self.port = self.httpd.server_address[1]

    def stop(self) -> None:
        self._stop.set()

    def serve(self) -> None:
        """Run until `quit` (ctl) or stop(); an exception stops the machine (braked, holding) first. The caller closes the session."""
        eng = self.engine
        threading.Thread(target=self.httpd.serve_forever, daemon=True, name="page").start()
        eng.log("legs daemon up; zero", eng.zero.round(2).tolist(), "port", self.port)
        try:
            prev = None
            while not self._stop.is_set():
                t0 = eng.clock.now()
                if prev is not None:  # the period since the last iteration's start (1/hz nominal; overruns counted in looptime)
                    eng.loop.observe(t0 - prev)
                prev = t0
                self._read_ctl()
                self._answer()
                eng.tick()
                self._write_status()
                eng.clock.sleep(max(0.0, 1 / self.hz - (eng.clock.now() - t0)))
        except ops.Quit:
            pass
        except Terminated as e:  # SIGTERM / SIGHUP (main() installs the handlers): the same stop as an exception
            eng.shutdown(f"terminated by {e}")
        except BaseException as e:
            eng.shutdown(f"exception {type(e).__name__}: {e}")
        finally:
            if eng.run is not None:
                eng.run.settle(2.0)  # the run file's writer thread has its end line down before the process goes
            self.httpd.shutdown()
            self.httpd.server_close()
            try:
                os.remove(os.path.join(self.ctl, "status.txt"))
            except OSError:
                pass

    def _read_ctl(self) -> None:
        path = os.path.join(self.ctl, "cmd")
        if not os.path.exists(path):
            return
        try:
            with open(path) as f:
                lines = f.read().splitlines()
            os.remove(path)
        except OSError:
            return
        for ln in lines:
            if ln.strip():
                ops.command(self.engine, ln)

    def _answer(self) -> None:
        while True:
            try:
                verb, args, box = self.reqs.get_nowait()
            except queue.Empty:
                return
            try:
                box["res"] = ops.api(self.engine, verb, args)
            except Exception as e:
                box["res"] = {"ok": False, "msg": repr(e)}
            box["ev"].set()

    def _write_status(self) -> None:
        eng = self.engine
        if eng.status_seq == self._seq:
            return
        self._seq = eng.status_seq
        tmp = os.path.join(self.ctl, "status.txt.tmp")
        with open(tmp, "w") as f:
            f.write(eng.status_txt)
        os.replace(tmp, os.path.join(self.ctl, "status.txt"))


def _handler(daemon: Daemon):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, code, body, ctype="application/json"):
            b = body if isinstance(body, bytes) else body.encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype + "; charset=utf-8")
            self.send_header("Content-Length", str(len(b)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(b)

        def do_GET(self):
            if self.path == "/api/status":
                self._send(200, json.dumps(daemon.engine.snap))
            elif self.path in ("/", "/index.html"):
                self._send(200, PAGE, "text/html")
            else:
                self._send(404, "{}")

        def do_POST(self):
            n = int(self.headers.get("Content-Length") or 0)
            try:
                args = json.loads(self.rfile.read(n) or b"{}")
            except ValueError:
                return self._send(400, json.dumps({"ok": False, "msg": "bad json"}))
            verb = self.path.rsplit("/", 1)[-1]
            box = {"ev": threading.Event(), "res": {"ok": False, "msg": "the loop did not answer"}}
            daemon.reqs.put((verb, args, box))
            box["ev"].wait(ANSWER_TIMEOUT)
            self._send(200, json.dumps(box["res"]))

    return Handler


def open_session(spec: machsel.MachineSpec, scale: float, runs_dir: str, stamp: str) -> Session:
    """The one seam: a Session on the spec's machine (emu: the crude plant, seed 3, `scale` link s per wall s; real: the calibration is required)."""
    os.makedirs(runs_dir, exist_ok=True)
    kw = {"emu": {"plant": "crude", "seed": 3}, "scale": scale} if spec.kind == "emu" else {}
    return Session.open(spec, **kw, prepare=False, ready_timeout=15, log_path=os.path.join(runs_dir, f"link-{stamp}.jsonl"))


def note_trim_pending() -> None:
    """A trim beyond MAX_ZERO that no re-zero has folded yet: said, never applied (applying it would run fold_zero, which enables the machine)."""
    from host.calstore import CalStore  # noqa: PLC0415 (the daemon's imports stay as they were)
    try:
        tp = CalStore().read().get("trim_pending")
    except (OSError, ValueError):  # (an unreadable file is the calibration gate's to refuse, not this log line's)
        return
    if tp:
        print(f"trim pending since {tp.get('at')} legs {tp.get('legs')} (not applied; re-zero from the truth, or "
              "`uv run python -m host.calcli trim-discard --by NAME`)", flush=True)


def main(argv=None) -> None:
    env = os.environ.get
    ap = argparse.ArgumentParser(prog="python -m host.legs.daemon", description="The legs-apart bench console: one process owns the machine")
    ap.add_argument("--machine", default=env("SP2_MACHINE"), metavar="emu|real:<device>", help="the machine (env SP2_MACHINE); real needs a signed-off calibration")
    ap.add_argument("--scale", type=float, default=float(env("SP2_SCALE", "0.25")), help="link seconds per wall second (emu only; default 0.25)")
    ap.add_argument("--port", type=int, default=int(env("SP2_PORT", paths.port("legsd"))))
    ap.add_argument("--bind", default=env("SP2_BIND", "127.0.0.1"), help="the page's address (default loopback; the bench: the tailnet address)")
    ap.add_argument("--runs", default=env("SP2_RUNS", str(paths.tapes_dir())), help="run files and the link log")
    ap.add_argument("--ctl", default=env("SP2_CTL", str(paths.state_dir() / "ctl")), help="the shell client's directory")
    args = ap.parse_args(argv)
    if not args.machine:
        ap.error("--machine emu|real:<device> (or SP2_MACHINE)")
    try:
        spec = machsel.parse(args.machine)
    except ValueError as e:
        ap.error(str(e))
    if spec.kind == "sim":
        ap.error("--machine sim has no link: emu or real:<device>")
    runs, ctl = os.path.expanduser(args.runs), os.path.expanduser(args.ctl)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    old = terminating()  # SIGTERM / SIGHUP raise Terminated: serve() stops the machine, then the session closes here
    session = None
    try:
        session = open_session(spec, args.scale, runs, stamp)
        note_trim_pending()
        Daemon(Engine(session, runs, f"link-{stamp}.jsonl", str(spec)), ctl, args.bind, args.port).serve()
    except Terminated as e:  # before the loop (the link was coming up) or in the close
        print(f"terminated by {e}", flush=True)
    finally:
        if session is not None:
            try:
                session.close()
            except Terminated:  # a second signal inside close() is ignored by the handler: the retry runs clean
                session.close()
        for sig, handler in old.items():
            signal.signal(sig, handler)


if __name__ == "__main__":
    main()
