"""Research only (read-ct2): the ball tests on the served machine in the emulator, the daemon before the change and with it, side by side.
uv run python review/ct2/emu.py OUT test G1,G3 SEED | nudge golf@40,-10 golf@-50,30"""
from __future__ import annotations

import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

sys.path.insert(0, ".")
from evals.agentbench.hub import Hub  # noqa: E402
from evals.servedbalance import free_port, read, told  # noqa: E402
from host.base.rigdata import PARK_POSE  # noqa: E402
from host.client.api import Client  # noqa: E402
from host.client.trials import run_trial  # noqa: E402
from host.served.runbundle import tape_file  # noqa: E402
from host.tapes.runlog import RunLog  # noqa: E402

OUT = Path(sys.argv[1])
CODES = ("was", "now")


class CodeHub(Hub):
    """A hub whose daemon is that of `code`."""

    def __init__(self, code: str, *extra: str):
        super().__init__(free_port(), 0.5, extra)
        self.code = code

    def start(self) -> Hub:
        with LOCK:
            os.environ["SP2_DAEMON_BIN"] = str(Path(f"ct2-bin/{self.code}").resolve())
            done = ThreadPoolExecutor(1).submit(Hub.start, self)
            while self.proc is None and not done.done():
                time.sleep(0.02)
        done.result()
        return self


import threading  # noqa: E402

LOCK = threading.Lock()


def motion(file: Path, secs: float) -> dict:
    run, doc = RunLog.read_tape(file)
    t, sp = np.asarray(run.tick_t, float), np.asarray(run.setpoint, float)
    at = np.arange(t[0], t[-1], 0.005)
    p = np.column_stack([np.interp(at, t, c) for c in sp.T])
    turn = np.hypot(*(p[2:, 3:5] - p[:-2, 3:5]).T) / 0.01
    go = np.hypot(*(p[2:, 0:2] - p[:-2, 0:2]).T) / 0.01
    age = np.asarray(run.aim_age_ms, float)
    ok = np.isfinite(age)
    log = [e for e in doc.events if e.get("type") == "log"]
    row = read(file, secs)
    return {
        "ended": row["ended"], "rms_mm": row["rms_mm"], "max_mm": row["max_mm"], "tilt_deg": row["tilt_deg"], "sway_deg": row["sway_deg"], "exits": row["exits"], "over": row["over"], "late_pct": row["late_pct"], "late": row["late"],
        "turn_p99": round(float(np.percentile(turn, 99)), 1), "turn_max": round(float(turn.max()), 1), "go_max_mm_s": round(float(go.max()), 1),
        "x_out_mm": round(float(np.abs(p[:, 0] - np.median(p[:, 0])).max()), 2),
        "age_p50": round(float(np.median(age[ok])), 1), "age_p99": round(float(np.percentile(age[ok], 99)), 1), "age_max": round(float(age[ok].max()), 1), "ticks_over_30ms": int((age[ok] > 30).sum()), "ticks": len(t),
        "whats": sorted({str(e.get("what")) for e in log}),
    }


def lines(hub: Hub, seen: int) -> list[str]:
    return [x for x in (hub.state_dir / "hub.log").read_text(errors="replace").splitlines() if x.startswith("CT2")][seen:]


def ready(hub: Hub) -> None:
    told(hub, "power", "enable")
    told(hub, "move", "--target", ",".join(f"{v:g}" for v in PARK_POSE))


def one(hub: Hub, code: str, name: str, xy: str, words: list[str], secs: float) -> dict:
    n = len(lines(hub, 0))
    told(hub, "sim", "place", f"xy={xy}")
    said = hub.cli("mode", "balance", *words, "--record", name, timeout=400)
    v = ((said.get("result") or {}).get("trial") or {}).get("test") or {}
    got = lines(hub, n)
    row = {"code": code, "run": name, "verdict": v.get("ok"), "void": v.get("void"), "why": v.get("why") or v.get("failure") or (said.get("error") or {}).get("message"),
           "into_cone": sum(x == "CT2 in the cone" for x in got), "out_of_cone": [x for x in got if "aimed at" in x]}
    file = tape_file(name, hub.state_dir / "tapes")
    row |= motion(file, secs) if file.is_file() else {"error": str(said.get("error"))[:400]}
    (OUT / f"{name}-{code}.json").write_text(json.dumps({"said": {k: x for k, x in v.items() if k not in ("each",)}, "row": row}, indent=1, default=str))
    return row


def tests(code: str, names: list[str], seed: int) -> list[dict]:
    with CodeHub(code, "--truth-ball", "tennis") as hub:
        ready(hub)
        out = [one(hub, code, f"ct2-{t}-{seed}", "0,0", ["--test", t, "--seed", str(seed)], 24.0) for t in names]
        out[0]["probe"] = lines(hub, 0)[:1]
        return out


def nudges(code: str, cases: list[str]) -> list[dict]:
    out = []
    for n, case in enumerate(cases):
        ball, xy = case.split("@")
        with CodeHub(code, "--truth-ball", ball) as hub:
            ready(hub)
            out.append(one(hub, code, f"ct2-nudge{n}", xy, ["--secs", "12"], 12.0) | {"case": case})
    return out


def late(code: str, cases: list[str]) -> list[dict]:
    """The ball is put on the plate once the balance runs, at rest: another size than the one believed in, so the plate is nudged to tell."""
    out = []
    for n, case in enumerate(cases):
        ball, xy = case.split("@")
        with CodeHub(code, "--truth-ball", ball) as hub:
            ready(hub)
            name, seen = f"ct2-late{n}", []
            cl = Client(f"http://127.0.0.1:{hub.port}")
            cl.claim()
            run = ThreadPoolExecutor(1).submit(run_trial, cl, {"type": "mode", "mode": "balance", "secs": 20.0, "record": name}, 60.0)
            cl.wait_for(lambda f: f["host"]["mode"] == "balance" and f["host"]["pose"][2] < 40, 120.0)
            time.sleep(2)
            cl.command({"type": "sim", "action": "place", "xy": [float(v) for v in xy.split(",")]})
            said = {}
            try:
                seen.append(run.result(300)["trial"].get("ended"))
            except Exception as e:  # (a trial that did not pass: its tape is read all the same)
                said = {"error": f"{type(e).__name__}: {e}"}
                seen.append(said["error"][:300])
            cl.close()
            got = lines(hub, 0)
            row = {"code": code, "run": name, "case": case, "into_cone": sum(x == "CT2 in the cone" for x in got), "out_of_cone": [x for x in got if "aimed at" in x], "polls": seen[-2:]}
            file = tape_file(name, hub.state_dir / "tapes")
            row |= motion(file, 20.0) if file.is_file() else {"error": str(said.get("error"))[:400]}
            if file.is_file():
                run_, _ = RunLog.read_tape(file)
                t, sp, age = np.asarray(run_.tick_t, float), np.asarray(run_.setpoint, float), np.asarray(run_.aim_age_ms, float)
                k = max(1, len(t) // 4000)
                (OUT / f"{name}-{code}-trace.json").write_text(json.dumps({"t": np.round(t[::k] - t[0], 4).tolist(), "sp": np.round(sp[::k, :5], 3).tolist(), "age": np.round(age[::k], 1).tolist()}))
            out.append(row)
    return out


def main() -> None:
    kind, *rest = sys.argv[2:]
    job = (lambda c: tests(c, rest[0].split(","), int(rest[1]))) if kind == "test" else (lambda c: late(c, rest)) if kind == "late" else (lambda c: nudges(c, rest))
    with ThreadPoolExecutor(2) as pool:
        both = list(pool.map(job, CODES))
    for pair in zip(*both, strict=True):
        for r in pair:
            print("RUN", json.dumps(r, default=str), flush=True)
    (OUT / "rows.json").write_text(json.dumps(both, indent=1, default=str))


main()
