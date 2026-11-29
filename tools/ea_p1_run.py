"""The felix side of EA-P1 (tools/ea_p1.py has the rules): scratch emu hubs on the scratch2 port, the runbook through a real
host.client Client, the takeover timed, and the crank-level loop's window read from the frame. Prints one line
`EA_P1_JSON {"rows": [...]}` (the rows tools/ea_p1.py judges) and exits 0 whatever the rows say: `sh tools/ea-p1.sh` decides.

    sh tools/run.sh 2 uv run python -m tools.ea_p1_run        # from oscar: the job runs on felix (tools/run.sh)

No hardware: each hub is `--machine emu` (the emulated G474), on scratch2's tailnet address and port (deploy/endpoints.json), and
its state in a temp dir. Lines this reads that only exist after P1 (the SP2_RIG rig, `host.client` verbs, the loop's p99) are named where used.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.request
from functools import partial
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools import ea_p1  # noqa: E402 — the rules and the runbook; import after the path is set

SERVICE = "scratch2"
BEAT_S = 0.2  # the frame poll while waiting for the loop window


def find(obj, key: str):
    """The first dict under `obj` that has `key` (the frame's legs block, wherever the server puts it)."""
    if isinstance(obj, dict):
        if key in obj:
            return obj
        for v in obj.values():
            hit = find(v, key)
            if hit is not None:
                return hit
    elif isinstance(obj, list):
        for v in obj:
            hit = find(v, key)
            if hit is not None:
                return hit
    return None


def hub_up(url: str, timeout: float = 60.0) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        try:
            with urllib.request.urlopen(url + "/api/robot", timeout=2):
                return True
        except OSError:
            time.sleep(0.5)
    return False


def start_hub(rig: str, state: Path) -> tuple[subprocess.Popen, str]:
    from host import paths  # noqa: PLC0415 — the endpoint table is the one source of the address
    addr, port = paths.bind_addr(SERVICE), paths.port(SERVICE)
    env = {**os.environ, "SP2_STATE_DIR": str(state), "SP2_RIG": rig}  # the served rig is an env var (machsel.rig_kind), not a flag
    log = open(state / f"hub-{rig}.log", "w")  # noqa: SIM115 — lives as long as the hub
    proc = subprocess.Popen(["uv", "run", "python", "-m", "host.server", str(port), addr, "--machine", "emu"],
                            cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT)
    return proc, f"http://{addr}:{port}"


def move_for(rig: str):
    """The first action (04 P1.10 step 11, and step 12's): platform: Z +2 mm at speed 0.2; crank-level: leg `all` to its angle + 1 at
    peak 3 deg/s (the crank rig's `move` verb; its fields are checked against the verb table after P1)."""
    def platform(client) -> None:
        client.move([0.0, 0.0, 2.0, 0.0, 0.0, 0.0], speed=0.2)

    def crank(client) -> None:
        th = find(client.frame(), "theta")
        base = th["theta"][0] if th else 0.0
        client.legs("move", legs="all", theta=base + 1.0, peak=3)
    return platform if rig == "platform" else crank


def takeover(url: str, rig: str) -> ea_p1.Row:
    """A holder claims and goes quiet (its tab hidden: no renewals); the agent claims until it succeeds. Timed from the holder's
    last command (the lease counts from there: LEASE 5 s, hwc.serve.lease)."""
    from host.client import Client  # noqa: PLC0415
    from host.client.api import Refused  # noqa: PLC0415
    holder = Client(url, who="holder")
    agent = Client(url, who="agent")
    try:
        holder.claim()
        holder.send({"type": "claim", "who": "holder"})  # the holder's last command: no renewal after it
        t0 = time.monotonic()
        while time.monotonic() - t0 < 2 * ea_p1.TAKEOVER_S + 4:
            try:
                agent.claim(timeout=0.5)
                return ea_p1.takeover_row(rig, time.monotonic() - t0)
            except Refused:
                time.sleep(0.1)
        return ea_p1.takeover_row(rig, None, "the agent's claim was refused until the time ran out")
    finally:
        for c in (holder, agent):
            try:
                c.close()
            except Exception:  # noqa: BLE001
                pass


def run_rig(rig: str, state: Path, rows: list) -> None:
    from host.client import Client  # noqa: PLC0415
    proc, url = start_hub(rig, state)
    try:
        if not hub_up(url):
            for k in range(1, ea_p1.RUNS + 1):
                rows.append(ea_p1.run_row(rig, k, [{"name": "hub", "ok": False, "s": 0.0, "error": "the hub did not answer"}]))
            rows.append(ea_p1.takeover_row(rig, None, "the hub did not answer"))
            return
        for k in range(1, ea_p1.RUNS + 1):
            clients: list = []
            try:
                client = Client(url, who="agent")
                clients.append(client)
                steps = ea_p1.runbook(client, rig, move_for(rig), partial(_new_client, url, clients), time.monotonic)
            except Exception as e:  # noqa: BLE001 — the run is a failing row, with the reason
                steps = [{"name": "connect", "ok": False, "s": 0.0, "error": f"{type(e).__name__}: {e}"}]
            finally:
                for c in clients:
                    try:
                        c.close()
                    except Exception:  # noqa: BLE001
                        pass
            rows.append(ea_p1.run_row(rig, k, steps))
        rows.append(takeover(url, rig))
    finally:
        proc.terminate()
        try:
            proc.wait(20)
        except subprocess.TimeoutExpired:
            proc.kill()


def _new_client(url: str, clients: list):
    """A fresh client for the runbook's step 12; kept so the run closes it."""
    from host.client import Client  # noqa: PLC0415
    c = Client(url, who="agent")
    clients.append(c)
    return c


def loop_window(url: str, seconds: float) -> dict | None:
    """The crank-level loop over `seconds` from the frame: its window's keys (p99_ms is what the rule needs; LoopStats must give it)."""
    from host.client import Client  # noqa: PLC0415
    c = Client(url, who="loop")
    try:
        end = time.monotonic() + seconds
        last = None
        while time.monotonic() < end:
            last = find(c.frame(fresh=True), "overruns") or last
            time.sleep(BEAT_S)
        return None if last is None else {k: last[k] for k in last if k in ("p99_ms", "overruns", "loops", "loop_ms_max")}
    finally:
        c.close()


def main() -> int:
    rows: list = []
    with tempfile.TemporaryDirectory(prefix="ea-p1-") as tmp:
        state = Path(tmp)
        for rig in ea_p1.RIGS:
            try:
                run_rig(rig, state, rows)
            except Exception as e:  # noqa: BLE001 — every rig's rows are judged, a crash included
                rows.append(ea_p1.Row(f"E3.{rig}.1", False, "crashed", "runbook to its end", f"{type(e).__name__}: {e}"))
        try:
            rows.append(loop_row(state))
        except Exception as e:  # noqa: BLE001 — the rows so far are printed whatever the loop did
            rows.append(ea_p1.Row("LOOP.crank-level", False, "crashed", f"p99 <= {ea_p1.P99_MS:g} ms", f"{type(e).__name__}: {e}"))
    print("EA_P1_JSON " + json.dumps({"rows": [r.__dict__ for r in rows]}))
    return 0


def loop_row(state: Path) -> ea_p1.Row:
    """The crank-level hub over LOOP_S: its loop window's row (the hub is stopped whatever happens)."""
    proc, url = start_hub("crank-level", state)
    try:
        if not hub_up(url):
            return ea_p1.loop_row(None)
        return ea_p1.loop_row(loop_window(url, ea_p1.LOOP_S))
    finally:
        proc.terminate()
        proc.wait(20)


if __name__ == "__main__":
    sys.exit(main())
