"""Replay a recorded run's command on a daemon, and print the stat of the replay.

    uv run python -m host.legs.replay RUNFILE --port N [--host H] [--peak 600] [--gate DEG]

The command is theta_cmd(prog) of RUNFILE (the executed path, ease not included: the daemon eases its own start), resampled every
tape.DT: the same input for every machine. The replay is labelled with the hash of the bytes it sends (`cmd_sha1`) and with the
original's root (`replay_of`: its own `cmd_root`, so a replay of a replay keeps the root): host/legs/gap.py groups runs by root. The daemon must be enabled and the legs at the path's start (a traj starts where the legs are,
host/crankrig/crankmap.py): arrive there first. Exit status 1 if the replay was aborted (Stop, a gate) or never finished."""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.request

from host import tape, tapestat


def call(host: str, port: int, path: str, body: dict | None = None) -> dict:
    req = urllib.request.Request(f"http://{host}:{port}/api/{path}", data=None if body is None else json.dumps(body).encode())
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read())


def request(rec: tape.Recording, peak: float = 600.0, gate: float | None = None) -> dict:
    """The `start` body of a replay: the executed command as a traj at DT, labelled with the hash of the bytes sent and the original's root."""
    traj = tapestat.command(rec).tolist()
    body = {"mode": "traj", "traj": traj, "dt": tape.DT, "peak": peak, "cmd_sha1": tape.command_hash(traj),
            "replay_of": tapestat.identity(rec)["cmd_root"]}
    if gate is not None:
        body["gate"] = gate
    return body


def replay(path: str, host: str, port: int, peak: float = 600.0, gate: float | None = None, timeout: float = 600.0) -> dict | None:
    """POST the run's command as a traj and wait for it to end; the daemon's run report {phase, why, stat, file, ...}, None on timeout."""
    body = request(tape.read(path), peak, gate)
    prev = (call(host, port, "status").get("run") or {}).get("n", 0)  # (the status is refreshed 5 times a link second: tell the new run from the last)
    res = call(host, port, "start", body)
    print(res, flush=True)
    if not res.get("ok"):
        return {"phase": "refused", "why": res.get("msg", ""), "stat": None}
    t0 = time.time()
    while time.time() - t0 < timeout:
        time.sleep(1)
        run = call(host, port, "status").get("run") or {}
        if run.get("n", 0) > prev and run.get("phase") in ("done", "aborted"):
            for _ in range(20):  # (the stat is computed after the run, off the control thread)
                if run.get("stat") is not None or not run.get("file"):
                    break
                time.sleep(0.5)
                run = call(host, port, "status").get("run") or run
            return run
    return None


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m host.legs.replay", description=(__doc__ or "").splitlines()[0])
    ap.add_argument("run", help="the recorded run file (.jsonl or .jsonl.gz)")
    ap.add_argument("--port", type=int, required=True)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--peak", type=float, default=600.0, help="deg/s: the speed bound given to the daemon (default: its own RUN_PEAK)")
    ap.add_argument("--gate", type=float, default=None, help="deg: Stop if a leg's error passes it (default: none)")
    ap.add_argument("--timeout", type=float, default=600.0, help="wall s to wait for the run to end")
    a = ap.parse_args(argv)
    run = replay(a.run, a.host, a.port, a.peak, a.gate, a.timeout)
    if run is None:
        print("timeout: the replay did not end", file=sys.stderr)
        return 1
    print(run.get("phase"), run.get("why"), json.dumps(run.get("stat")))
    print("file:", run.get("file"))
    return 0 if run.get("phase") == "done" else 1


if __name__ == "__main__":
    sys.exit(main())
