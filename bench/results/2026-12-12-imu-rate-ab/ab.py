"""IMU stream rate A/B (plan Phase 0), drives Enabled and holding still: for each condition the ESP is set, then the hub's session
recording (the HEALTH frames, 10 Hz) runs WINDOW_S and the counters' rates over the window go to one JSON line.

uv run python bench/results/2026-12-12-imu-rate-ab/ab.py <hub> <out.jsonl> <cond> [<cond> ...]    (SP2_STATE_DIR = the hub's state)
cond: off | imu<hz> | hb<hz>p<pad>  (heartbeat rate with filler: lines through the G474's parser with no AUXLINE/USB cost)
Stops at once (the stream off, the drives stopped and held) when a leg's giveups grow, tx_refused rate passes ABORT_TX, or the state leaves `on`."""

import json
import os
import re
import sys
import time


from host.client.api import Client
from host.client.cli import hub_url
from host.tapes import tapename
from host.tapes.runlog import FIELDS, LEG_FIELDS, RunLog

WINDOW_S, SETTLE_S, ABORT_TX = (
    60.0,
    5.0,
    1000.0,
)  # tx_refused/s: ten times the 12-04 1 kHz figure (152-168/s) is a drive in trouble


def esp(c, text: str, wait: float = 0.5) -> list[str]:
    got = c.ask({"type": "esp", "action": "send", "text": text, "wait": wait}, timeout=6.0) or {}
    return [ln["text"] for ln in got.get("lines", [])]


def apply(c, cond: str) -> list[str]:
    said: list[str] = []
    if cond == "off":
        said += esp(c, "imu 0") + esp(c, "rate 50") + esp(c, "pad 0")
    elif m := re.fullmatch(r"imu(\d+)", cond):
        said += esp(c, "rate 50") + esp(c, "pad 0") + esp(c, f"imu {m[1]}")
    elif m := re.fullmatch(r"hb(\d+)p(\d+)", cond):
        said += esp(c, "imu 0") + esp(c, f"rate {m[1]}") + esp(c, f"pad {m[2]}")
    else:
        raise SystemExit(f"cond {cond!r}")
    return said


def rates(path: str, t0: float) -> dict:
    run, _ = RunLog.read_tape(path, frames=False)
    h = run.health
    if not h.present:
        return {"error": "no HEALTH in the tape"}
    keep = h.t >= h.t[0] + t0
    span = float(h.t[keep][-1] - h.t[keep][0])
    rate = lambda a: float((int(a[keep][-1]) - int(a[keep][0])) / span)
    out = {"span_s": round(span, 2), "health_frames": int(keep.sum())}
    out |= {f: round(rate(h.core[f]), 3) for f in FIELDS}
    out |= {f"{f}_leg": [round(rate(h.leg[f][:, i]), 3) for i in range(6)] for f in LEG_FIELDS}
    return out


def counts(c) -> dict:
    ln = (esp(c, "counts") or [""])[-1]
    return {k: int(v) for k, v in re.findall(r"(\w+)=(\d+)", ln)}


def main() -> None:
    hub, out, conds = sys.argv[1], sys.argv[2], sys.argv[3:]
    c = Client(hub_url(hub), who="imu-rate-ab")
    c.claim()
    try:
        if c.frame(fresh=True)["host"]["power"]["state"] != "on":
            c.power("enable", timeout=20)
            time.sleep(2.0)
        for cond in conds:
            said = apply(c, cond)
            time.sleep(SETTLE_S)
            c0 = counts(c)
            name = f"imuab-{cond}-{int(time.time())}"
            c.command({"type": "rec", "action": "start", "name": name})
            t_end, why = time.monotonic() + WINDOW_S, None
            while time.monotonic() < t_end and not why:
                time.sleep(1.0)
                f = c.frame(fresh=True)
                if f["host"]["power"]["state"] != "on":
                    why = f"state {f['host']['power']['state']}"
            c.command({"type": "rec", "action": "end"})
            doc = c.wait_recorded(name, timeout=90.0)
            c1 = counts(c)
            row = {
                "cond": cond,
                "said": said,
                "doc": doc.get("path"),
                "aborted": why,
                "esp_counts": {"before": c0, "after": c1},
            }
            tape = os.path.join(os.environ["SP2_STATE_DIR"], "tapes", name + tapename.SUFFIX)
            row |= rates(tape, SETTLE_S) if os.path.exists(tape) else {"error": f"no tape {tape}"}
            row["tape"] = tape
            with open(out, "a") as fh:
                fh.write(json.dumps(row) + "\n")
            print(
                json.dumps(
                    {
                        k: row.get(k)
                        for k in (
                            "cond",
                            "aborted",
                            "tx_refused",
                            "f5_deferred",
                            "skips_leg",
                            "slips_leg",
                            "giveups_leg",
                        )
                    }
                ),
                flush=True,
            )
            g = row.get("giveups_leg")
            if why or (g and any(g)) or row.get("tx_refused", 0) > ABORT_TX:
                print("ABORT: stopping the stream and the drives", flush=True)
                break
    finally:
        esp(c, "imu 0")
        esp(c, "rate 50")
        esp(c, "pad 0")
        c.close()


if __name__ == "__main__":
    main()
