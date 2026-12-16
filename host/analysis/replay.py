"""Replay a recorded run's command on the served machine (host.client: the legs bench's hub), and print the stat of the replay.

    uv run python -m host.client --hub <hub> legs start … (the command: this module's replay(), the same traj as RUNFILE)
    uv run python -m host.analysis.replay RUNFILE [--hub dev|sim|real|emu:<port>|URL] [--peak 600] [--gate DEG]

The command is theta_cmd(prog) of RUNFILE (the executed path, ease not included: the loop eases its own start), resampled every
tape.REPLAY_DT: the same input for every machine; it is labelled with the hash of the bytes sent (`cmd_sha1`) and with the original's
root (`replay_of`): host/analysis/gap.py groups runs by root. The legs must be enabled and at the path's start (a traj starts where
the legs are, host/rules/admit.py): arrive there first. Exit status 1 if the replay was aborted (Stop, a gate) or never finished."""

from __future__ import annotations

import argparse
import json
import sys
import time

from host import client as hc
from host.client.cli import hub_url

from host.tapes import tape, tapestat


def request(rec: tape.TapeFile, peak: float = 600.0, gate: float | None = None) -> dict:
    """The `legs start` body of a replay: the executed command as a traj at DT, labelled with the hash of the bytes sent and the original's
    root (its own `cmd_root`, so a replay of a replay keeps the root: host/analysis/gap.py groups by it)."""
    traj = tapestat.command(rec).tolist()
    body = {
        "traj": traj,
        "dt": tape.REPLAY_DT,
        "peak": peak,
        "cmd_sha1": tape.command_hash(traj),
        "replay_of": tapestat.identity(rec)["cmd_root"],
    }
    if gate is not None:
        body["gate"] = gate
    return body


def replay(path: str, url: str, peak: float = 600.0, gate: float | None = None, timeout: float = 600.0) -> dict | None:
    """Send the run's command as a legs.start traj and wait for its end; the run's report {phase, why, stat, file, n}, None on timeout."""
    body = request(tape.read(path), peak, gate)
    with hc.Client(url) as c:
        c.claim()
        prev = (c.frame(fresh=True)["legs"].get("run") or {}).get("n", 0)  # (tell the new run from the last one)
        c.script("traj", **body)
        t0 = time.time()
        while time.time() - t0 < timeout:
            time.sleep(0.5)
            run = c.frame(fresh=True)["legs"].get("run") or {}
            if run.get("n", 0) > prev and run.get("phase") in ("done", "aborted"):
                for _ in range(20):  # (the stat is computed after the run, off the loop)
                    if run.get("stat") is not None or not run.get("file"):
                        break
                    time.sleep(0.5)
                    run = c.frame(fresh=True)["legs"].get("run") or run
                return run
    return None


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m host.analysis.replay", description=(__doc__ or "").splitlines()[0])
    ap.add_argument("run", help="the recorded run file (.jsonl or .jsonl.gz)")
    ap.add_argument("--hub", default="dev", help="dev (default) | sim | real | emu:<port> | URL")
    ap.add_argument(
        "--peak", type=float, default=600.0, help="deg/s: the speed bound given to the loop (default: its own RUN_PEAK)"
    )
    ap.add_argument("--gate", type=float, default=None, help="deg: Stop if a leg's error passes it (default: none)")
    ap.add_argument("--timeout", type=float, default=600.0, help="wall s to wait for the run to end")
    a = ap.parse_args(argv)
    run = replay(a.run, hub_url(a.hub), a.peak, a.gate, a.timeout)
    if run is None:
        print("timeout: the replay did not end", file=sys.stderr)
        return 1
    print(run.get("phase"), run.get("why"), json.dumps(run.get("stat")))
    print("file:", run.get("file"))
    return 0 if run.get("phase") == "done" else 1


if __name__ == "__main__":
    sys.exit(main())
