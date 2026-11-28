"""HTTP routes for the local bench console."""
import json
import signal
import sys

from . import lab_settings as settings
from http.server import BaseHTTPRequestHandler
from pathlib import Path

from . import lab_runs
from .jog_guard import allowed
from .lab_analysis import analyze

BENCH = Path(__file__).parent
ROUTES = {"/": "motor.html", "/motor": "motor.html", "/fan": "fan.html", "/imu": "imu.html",
          "/ui.css": "ui.css", "/ui.js": "ui.js", "/oscillation.js": "oscillation.js", "/lab_history.js": "lab_history.js", "/group.js": "group.js"}


def serve(rig, server) -> None:
    """Serve `server` until the process is told to end: SIGTERM, SIGHUP or Ctrl-C. Then the page's own Stop (rig.stop_all: every drive
    braked and holding), the bridge's port let go, and the HTTP port released (server_close) — also when serving raised."""
    def ended(signum, _frame):
        raise SystemExit(128 + signum)

    old = {sig: signal.signal(sig, ended) for sig in (signal.SIGTERM, signal.SIGHUP)}
    try:
        server.serve_forever()
    finally:
        try:
            print(f"stopping: {rig.stop_all()}", file=sys.stderr)
        except Exception as exc:  # noqa: BLE001 — the stop is the last word of a process that is ending: said, not raised over the rest
            print(f"stop failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        rig.br.close()
        server.server_close()
        for sig, handler in old.items():
            signal.signal(sig, handler)


TYPES = {".html": "text/html; charset=utf-8", ".css": "text/css", ".js": "text/javascript"}


def handler(rig):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def reply(self, code: int, body: bytes, ctype: str):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def refused(self, method: str) -> bool:
            why = allowed(dict(self.headers.items()), self.connection.getsockname()[1], method)  # the port this request came in on
            if why:
                self.reply(403, why.encode(), "text/plain; charset=utf-8")
            return why is not None

        def do_GET(self):
            if self.refused("GET"):
                return
            name = ROUTES.get(self.path)
            if name:
                self.reply(200, (BENCH / name).read_bytes(), TYPES[Path(name).suffix])
            elif self.path == "/api/state":
                self.reply(200, json.dumps(rig.snapshot()).encode(), "application/json")
            elif self.path == "/api/runs":
                current = rig.osc.snapshot()
                self.reply(200, json.dumps(lab_runs.history(current["run_id"] if current["active"] else None)).encode(), "application/json")
            elif self.path.startswith("/api/runs/"):
                parts = self.path.split("/")
                if len(parts) == 5 and parts[4] == "samples":
                    try:
                        data = lab_runs.samples(parts[3])
                        self.reply(200 if data is not None else 404, json.dumps(data).encode(), "application/json")
                    except (OSError, ValueError, EOFError):
                        self.reply(422, b'{"error":"incomplete or unreadable event log"}', "application/json")
                    return
                if len(parts) == 5 and parts[4] == "analysis":
                    try:
                        path = lab_runs.artifact(parts[3], "raw")
                        manifest = lab_runs.artifact(parts[3], "manifest")
                        if path is None or manifest is None:
                            self.reply(404, b"", "text/plain")
                        else:
                            cid = int(json.loads(manifest.read_text())["meta"]["config"]["id"])
                            self.reply(200, json.dumps(analyze(path, cid)).encode(), "application/json")
                    except (OSError, ValueError, EOFError, KeyError):
                        self.reply(422, b'{"error":"incomplete or unreadable raw data"}', "application/json")
                    return
                path = lab_runs.artifact(parts[3], parts[4]) if len(parts) == 5 else None
                if path:
                    self.reply(200, path.read_bytes(), "application/json" if parts[4] == "manifest" else "application/gzip")
                else:
                    self.reply(404, b"", "text/plain")
            else:
                self.reply(404, b"", "text/plain")

        def do_POST(self):
            if self.refused("POST"):
                return
            try:
                self.post_command()
            except (OSError, ConnectionError) as exc:
                rig.lab.fault(f"command failed: {exc}")
                self.reply(200, json.dumps({"msg": f"command failed: {exc}"}).encode(), "application/json")
            except (TypeError, ValueError) as exc:
                self.reply(200, json.dumps({"msg": f"invalid request: {exc}"}).encode(), "application/json")

        def post_command(self):
            req = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
            op = req.get("op", "")
            if op == "scan":
                msg = rig.scan()
            elif op == "reconnect":
                msg = rig.reconnect()
            elif op == "clear_fault":
                msg = "fault cleared" if rig.br.error is None and not getattr(rig.br, "tainted", False) and rig.lab.clear_fault() else "fault remains: reconnect or stop first"
            elif op == "osc_start":
                msg = rig.osc.start(int(req.get("id", 0)), req.get("amplitude"), req.get("omega"),
                                    req.get("duration"), req.get("profile", "sine"), req.get("omega_end"),
                                    req.get("rise", 0), req.get("fall", 0), req.get("axis_unit", "output"))
            elif op == "command_hz":
                msg = rig.set_command_hz(req.get("arg"))
            elif op == "read_hz":
                msg = rig.set_read_hz(req.get("arg"))
            elif op == "lead_ms":
                msg = rig.set_lead_ms(req.get("arg"))
            elif op == "ff_ms2":
                msg = settings.apply(rig, "ff_ms2", req.get("arg"))
            elif op in ("move_rpm", "spin_rpm", "spin_s"):
                msg = settings.set_speed(rig, op, req.get("arg"))
            elif op == "group_start":
                msg = rig.group.start(req.get("ids", []), req)
            elif op == "group_stop":
                rig.group.stop()
                msg = "group stop requested"
            elif op == "osc_stop":
                msg = rig.stop_all()
            elif op == "bus":  # the bridge's S lines: each bus's state and error counters
                msg = rig.aux(lambda: " | ".join(rig.br.bus_states()) or "bus: no S reply from the bridge")
            elif op == "fan":
                msg = rig.aux(lambda: rig.fan(float(req.get("arg", 0)), bool(req.get("raw", False))))
            elif op in ("imu_zero", "imu_reset"):
                msg = rig.imu_tare(op)
            elif op == "stop_all":
                msg = rig.stop_all()
            else:
                arg = req.get("arg")
                try:
                    msg = rig.act(int(req.get("id", 0)), op, None if arg is None else float(arg))
                except (RuntimeError, ConnectionError) as e:  # a write the drive did not take (set_mode's read-back)
                    msg = f"ID{req.get('id')} {op} failed: {e}"
            rig.say(msg)
            self.reply(200, json.dumps({"msg": msg}).encode(), "application/json")

    return H


