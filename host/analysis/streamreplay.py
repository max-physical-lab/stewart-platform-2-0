"""Play a Stream's targets into a hub at their own timing, under a session recording (#390): the same input on sim, emu and real.

    uv run python -m host.analysis.streamreplay --tape TAPE [--hub sim|emu:<port>|real|URL] [--name N] [--hold S]
    uv run python -m host.analysis.streamreplay --synth smooth|flick [--sender drag60|slider30] [--seed N] [--secs S] [--hub …]
    … [--omega W]   the stream filter's bandwidth (rad/s, host/rules/streamband.py) sent with every target; left out: the hub's own

`--tape`: the stream_in targets of a session recording (host/analysis/streamana.py arrivals), sent at their recorded spacing.
`--synth`: a hand (`hand`: smooth sines, or 15 mm flicks with rests) as the page would send it (`sends`: drag once per frame, or a slider
whose targets wait on the wall's verdict, web/control/drag.js and web/control/target.js), offsets from the hub's home. The machine must be
on (`power enable`); this client takes the lease, starts `rec start`, plays the targets as `stream` commands, holds `--hold` s and ends
the recording. Prints {name, path, tape} of the recording (the tape is on the hub's Mac: run this there, or copy it), which streamana
reads. A `stream` has no reply on the wire: a target the host refused is still in stream_in (kept as it arrived), and the frames'
host.limit say why."""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import numpy as np

from host import client as hc
from host.client.cli import hub_url
from host.analysis.streamana import arrivals
from host.served import runbundle
from host.tapes import tape

SENDERS = {
    "drag60": (1 / 60, 0.002, 0.03),
    "slider30": (1 / 30, 0.004, 0.0),
}  # (interval s, send jitter s, share of frames dropped)
FADE = 0.5  # s: a smooth hand's fade-in from rest


def hand(kind: str, t: np.ndarray, seed: int) -> np.ndarray:
    """A hand's pose offsets from home (mm, deg), (n, 6): `smooth` three sines 0.3–1.5 Hz each on x (15 mm), y (10 mm) and yaw (5°), faded
    in from rest over FADE s; `flick` 15 mm moves on x every 0.7 s, each a 0.15 s min-jerk, from 0.3 s."""
    rng = np.random.default_rng(seed + 1000)
    t = np.asarray(t, float)
    h = np.zeros((t.size, 6))
    if kind == "smooth":
        for ax, amp in ((0, 15.0), (1, 10.0), (5, 5.0)):
            for f in rng.uniform(0.3, 1.5, 3):
                h[:, ax] += amp / 3 * np.sin(2 * np.pi * f * t + rng.uniform(0, 2 * np.pi))
        u = np.clip(t / FADE, 0, 1)
        return h * (10 * u**3 - 15 * u**4 + 6 * u**5)[:, None]
    for k, t0 in enumerate(np.arange(0.3, float(t.max(initial=0.0)) - 0.5, 0.7)):
        u = np.clip((t - t0) / 0.15, 0, 1)
        h[:, 0] += (15.0 if k % 2 == 0 else -15.0) * (10 * u**3 - 15 * u**4 + 6 * u**5)
    return h


def sends(sender: str, secs: float, rng) -> np.ndarray:
    """The page's send times (s) over `secs`: every interval, jittered, some frames dropped (SENDERS)."""
    iv, jit, drop = SENDERS[sender]
    n = int(np.ceil(secs / iv))
    ts = np.sort(np.clip(np.arange(n) * iv + rng.normal(0, jit, n), 0, secs))
    return ts[rng.uniform(size=ts.size) >= drop]


def from_tape(path: str) -> tuple[np.ndarray, np.ndarray]:
    """(s from the first, absolute targets) of a recording's stream_in events."""
    t, _, tgt = arrivals(tape.read(path))
    if not t.size:
        raise SystemExit(f"{path}: no stream_in events (a session recording made while a Stream ran)")
    return t - t[0], tgt


def play(c, t: np.ndarray, targets: np.ndarray, name: str, hold: float = 1.0, omega: float | None = None) -> dict:
    """Under `rec start name`: each target sent as a `stream` command at its time (s from now; with `omega`, rad/s), then `hold` s, then
    `rec end`."""
    extra = (
        {} if omega is None else {"omega": float(omega)}
    )  # (each with `ask`, counted from 1 as the page counts its commands: the
    # host's stream_in keeps it, so streamana's ask_gaps counts what the inbox coalesced; host/client/api.py send adds none)
    c.command({"type": "rec", "action": "start", "name": name})
    t0 = time.perf_counter()
    try:
        for ask, (when, tgt) in enumerate(zip(t, targets, strict=True), 1):
            while (left := t0 + float(when) - time.perf_counter()) > 0:
                time.sleep(left - 0.001 if left > 0.002 else 0)  # (asleep to 1 ms before, then a short spin)
            c.send({"type": "stream", "target": [float(v) for v in tgt], "ask": ask, **extra})
        time.sleep(hold)
    finally:
        c.command({"type": "rec", "action": "end"})
    rec = c.wait_recorded(name, timeout=120.0)
    return {"name": name, "path": rec.get("path"), "tape": str(runbundle.tape_file(name)), "targets": int(len(t))}


def main() -> None:
    a = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    src = a.add_mutually_exclusive_group(required=True)
    src.add_argument("--tape")
    src.add_argument("--synth", choices=("smooth", "flick"))
    a.add_argument("--sender", choices=sorted(SENDERS), default="drag60")
    a.add_argument("--seed", type=int, default=1)
    a.add_argument("--secs", type=float, default=7.0)
    a.add_argument("--hub", default="sim")
    a.add_argument("--name")
    a.add_argument("--hold", type=float, default=1.0)
    a.add_argument("--omega", type=float)
    ns = a.parse_args()
    c = hc.Client(hub_url(ns.hub))
    try:
        if not c.wait("on", timeout=2.0):
            raise SystemExit("the machine is not on: power enable first (a stream needs it)")
        c.claim()
        if ns.tape:
            t, targets = from_tape(ns.tape)
        else:
            rng = np.random.default_rng(ns.seed)
            t = sends(ns.sender, ns.secs, rng)
            targets = np.asarray(c.hello()["home"], float) + hand(ns.synth, t, ns.seed)
        name = (
            ns.name
            or f"stream-{Path(ns.tape).name.split('.')[0] if ns.tape else f'{ns.synth}-{ns.sender}-{ns.seed}'}{'' if ns.omega is None else f'-w{ns.omega:g}'}-{time.strftime('%m%d-%H%M%S')}"
        )
        print(json.dumps(play(c, t, targets, name, ns.hold, ns.omega)))
    finally:
        c.close()


if __name__ == "__main__":
    main()
