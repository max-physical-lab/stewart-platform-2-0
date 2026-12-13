"""An answered verb's ask (host/client/cli.py): the wait it is given, and what of its answer an agent is shown."""

from __future__ import annotations

import math
from typing import Any

from host.base.refused import Refused

from ..contract.verbs import rig_of_hello
from .api import Client
from .digest import ball_motion, busy, way_out
from .envelope import Fail
from .prediction import of_compile
from .reasons import counts_line, saved_as, stale_reads

COMPILE_WAIT_S = 250.0  # s a `routines compile` may go without a word from the host (its walk's progress stirs the wait, Client.wait_until); the host answers one whose worker is silent COMPILE_S = CERTIFY_S = 120 s (host/served/realroutines.py), and that answer is the reason a compile fails
ESP_FLASH_S = 120.0  # s an `esp flash` may take (espflash.flash: ~15 s to send, BOOT to answer; a resend costs STALL)


QUICK = frozenset(
    {("runs", "list"), ("runs", "delete"), ("routines", "list"), ("routines", "get"), ("routines", "save"), ("routines", "delete")}
)  # answered at once: no estimate line (its "N runs on oscar" is the run history's, not the catalogue's)

DRIVES_ON = ("move", "stream", "script")  # modes whose verbs need the drives on, which hello.readiness does not say
WAIT_STATES = ("on", "off", "stopped", "fault", "ball_at_rest", "idle")  # what `wait` takes: the power states, the ball's rest, no motion (Client.wait)


def wait_late(c: Client, state: str, timeout: float, t0: float | None = None) -> str:
    """Why `wait STATE` timed out, in what the last frame says, and the command that gets there. `t0`: state.t when the wait began, which gives the
    machine's pace against wall time, so a running script's time left becomes a --timeout."""
    f = c.frame()
    motion = ball_motion(f) if state == "ball_at_rest" else None
    what = f"the ball was still moving ({motion})" if motion is not None else "still moving" if state == "idle" else f"not {state}"
    said = [
        f"{what} after {timeout:g} s of wall clock (state.t runs at the machine's own pace, slower than wall time under load; it stands still while the world is paused)"
    ]
    h = f["host"]
    said.append(_longer(h.get("script"), f.get("t"), t0, timeout) if state != "ball_at_rest" else "`--timeout S` waits longer")
    if state == "stopped":
        power = (h.get("power") or {}).get("state")
        said.append(f"`stopped` is the drives' power state (now {power}; `power stop` makes it), not the end of a motion: `wait idle` waits for that")
    if state == "on" and (way := (h.get("power") or {}).get("next")):  # (waiting does not turn drives on: a command does)
        said.append(f"waiting alone does not turn the drives on: `{way[0]}`")
    elif state not in ("idle", "stopped") and busy(h):
        said.append(f"a {h['mode']} is still under way: `wait idle` waits for its end")
    if holder := way_out(f, c.you):
        said.append(holder)
    return "; ".join(said)


def new_emulator(c: Client, timeout: float) -> dict:
    """`sim kind` and `sim reset` open a new emulator and the hub answers at once: the command ends when the new one is up, so the next finds it."""
    if not c.wait_for(lambda f: f["host"]["power"]["state"] != "fault", timeout):
        raise TimeoutError(f"the new emulator is not up after {timeout:g} s: {c.frame()['host']['power'].get('fault')}")
    return {"note": "a new emulator is up: its drives are stopped (`power enable`) and there is no ball (`sim place`); nothing of the world before it is left"}


def _longer(script: dict | None, t: float | None, t0: float | None, timeout: float) -> str:
    """What to give --timeout: the running script's time left, at the pace state.t ran while we waited."""
    left = script["T"] - script["elapsed"] if script and "T" in script and "elapsed" in script else 0.0
    if left <= 0:
        return "`--timeout S` waits longer"
    pace = (t - t0) / timeout if t is not None and t0 is not None else 0.0
    said = f"the script has {left:.0f} s of state.t left"
    return f"{said}: `--timeout {math.ceil(1.2 * left / pace)}` covers it" if pace > 0 else f"{said}: `--timeout S` waits longer"


def wait_answer(c: Client, ns: Any) -> object:
    """`wait STATE`: until the machine is; for the ball's rest, the answer says when (state.t) it came to rest, BALL_REST_HOLD_S before `wait` returned."""
    t0 = c.frame().get("t")
    if not c.wait(ns.state, ns.timeout):
        raise Fail("timeout", wait_late(c, ns.state, ns.timeout, t0))
    return {"ball_at_rest_since_t": c.rest_since, "seen_moving": c.rest_moving} if ns.state == "ball_at_rest" else None


NO_END = "unknown: the recording holds no end (cut off, or older than the field)"


def tripped(got: dict) -> dict:
    """`runs list` with each run's `trip`: null when it ran to its end, else `ended`'s words (a guard trip or a fault ends a run); no end line: `NO_END`."""
    return {**got, "runs": [{**r, "trip": None if r.get("ended") == "done" else r.get("ended") or NO_END} for r in got.get("runs", [])]}


def _listed(label: str, got: dict) -> dict:
    """`runs list` and `routines list` as an agent reads them: the runs' trips, no routine `preview` (the pages' drawing of it, half of their
    bytes; `routines get NAME` keeps it, #792), and what to do when no routine is saved."""
    if label == "runs list":
        got = tripped(got)
    if "routines" in got:
        got = {**got, "routines": [{k: v for k, v in r.items() if k != "preview"} for r in got["routines"]]}
    if label == "routines list" and not got.get("routines"):
        got = {
            **got,
            "note": "no routine is saved here: `routines compile GEN --params '{}'` (GEN: see its --help) answers an id, `routines save NAME --compiled ID` keeps it, `run --routine NAME` plays it",
        }
    return got


COMPILE_SHOWN = ("id", "duration", "peak", "check", "conditions")  # what an agent needs of a compile's answer; `--full`: the rest


def compiled_brief(got: dict) -> dict:
    note = "`routines save NAME --compiled <id>` keeps it (check.bad null: it may run); `peak` is an offset from home; `--full` prints the rest"
    return {**{k: got[k] for k in COMPILE_SHOWN if k in got}, "omitted": sorted(set(got) - set(COMPILE_SHOWN)), "note": note}


def runs_picked(got: dict, name: str | None = None, last: float | None = None, brief: bool = False) -> dict:
    """`runs list --name/--last/--brief`: the runs asked for (they come newest first), without the routines (`routines list` has them)."""
    if name is None and last is None and not brief:
        return got
    runs = [r for r in got.get("runs", []) if name is None or name in r.get("name", "")]
    runs = runs if last is None else runs[: max(int(last), 0)]
    if brief:
        runs = [_run_line(r) for r in runs]
    return {"runs": runs, "of": len(got.get("runs", []))}


def _run_line(r: dict) -> dict:
    score = r.get("tracking") or {}
    out = {k: r.get(k) for k in ("name", "ended", "duration_s")}
    if mm := score.get("track_mm"):
        out["track_mm"] = {k: mm[k] for k in ("max", "rms") if k in mm}
    if line := counts_line(score):
        out["counts"] = line
    if ball := r.get("ball"):
        out["ball"] = {k: ball[k] for k in ("held_s", "final_mm", "reach_s", "tol", "measured", "why") if k in ball}
    return out


def _existing(c: Client, msg: dict, why: str, timeout: float) -> dict:
    """A refused `routines save` whose routine is saved already: that is the save's answer (the same content is one routine), else the refusal stands."""
    if (twin := saved_as(why)) is None:
        raise Refused(why, re="routines")
    note = f"this compiled routine is saved as {twin!r} already: nothing new is stored"
    if twin != msg.get("name"):
        note += f" and there is no {msg.get('name')!r}; `run --routine {twin}` plays it"
    return {"name": twin, "id": msg.get("compiled"), "note": note}


def _shown(label: str, got: object, opts: dict) -> object:
    """What of an answer the command line prints."""
    if not isinstance(got, dict):
        return got
    if label in ("runs list", "routines list"):
        got = _listed(label, got)
    if label == "runs list":
        return runs_picked(got, opts.get("name"), opts.get("last"), bool(opts.get("brief")))
    if label == "routines save" and isinstance(got.get("routine"), dict):  # (the preview is the pages' drawing, 4 KB: `routines get NAME` keeps it)
        return {**got, "routine": {k: v for k, v in got["routine"].items() if k != "preview"}}
    if label == "routines compile" and not opts.get("full"):
        return compiled_brief(got)
    if label == "routines compile" and isinstance(got.get("plot"), dict):  # (the page's plot data is 9/10 of the answer: not an agent's)
        return {**got, "plot": {"omitted": "the control page's plot data", "samples": len(got["plot"].get("t") or [])}}
    return got


def ask(c: Client, msg: dict, timeout: float, opts: dict | None = None) -> object:
    from tools.estimate import timed  # the verb's estimate before it runs, and its run recorded (tools/estimate.py)

    label = " ".join(str(msg[k]) for k in ("type", "action") if msg.get(k))
    wait = timeout
    if msg.get("action") == "flash":
        wait = max(timeout, ESP_FLASH_S)
    elif (msg["type"], msg.get("action")) == ("routines", "compile"):
        wait = max(timeout, COMPILE_WAIT_S)
    opts = opts or {}
    try:
        got = c.ask(msg, wait) if (msg["type"], msg.get("action")) in QUICK else timed(f"client {label}", lambda: c.ask(msg, wait))
    except Refused as e:
        if label != "routines save":
            raise
        return _existing(c, msg, str(e), timeout)
    shown = _shown(label, got, opts)
    if label == "routines compile" and isinstance(got, dict) and isinstance(shown, dict):
        if (predicted := of_compile(c, msg, got, opts.get("tol"), wait)) is not None:
            return {**shown, "predicted": predicted}
    return shown


RUN_NOTE = (
    "the recording's sample arrays are left out (`--out FILE` writes the whole document). meta.ended = `done`: it ran to its end; anything else is why it stopped "
    "(a guard trip or fault says so there, and in meta.events, the session's event log lines it kept; both empty/done = nothing tripped; no meta.ended at all: how it ended is unknown, the recording was cut off or is older than the field). meta.tracking = its score (host/base/tracking.py; read.legs_ms[i] is leg i's own read age (legs are numbered 0-5 everywhere), null = never read; read.oldest_legs = the leg numbers with the largest max, so the oldest read ([] = no leg was read); read.age_ms counts only the samples where all six had been read, at_s = when its max was); "
    "meta.loop = the 800 Hz loop: overruns = ticks that started over a period late, late_by = what held the tick before, lock (a command or plan held it), work (its own computing) or wake (the OS did not run it in time); skipped = ticks never run"
)


def route_brief(path: str, doc: Any, full: bool) -> Any:
    """What of a route's answer is printed: all of it with `--full`, else a recording without its sample arrays, frames without what only the page draws."""
    if full:
        return doc
    if not (path.endswith("/frames") and isinstance(doc, dict) and isinstance(doc.get("frames"), list)):
        return run_brief(path, doc)
    rows = [
        {"t": f["t"], "setpoint": f["host"]["setpoint"], "pose": f["host"]["pose"], **({"script_s": s["elapsed"]} if (s := f["host"].get("script")) else {})}
        for f in doc["frames"]
    ]
    return {**doc, "frames": rows, "note": "`--full` prints each frame whole, as the page gets it (joint vectors, power, lease: KB each)"}


def run_brief(path: str, doc: Any) -> Any:
    """`runs get NAME` without `--out`: the recording's own facts and its score; its sample arrays (megabytes) as counts."""
    if not (path.startswith("/runs/") and path.endswith(".json") and isinstance(doc, dict)):
        return doc

    def counted(v: Any) -> Any:  # (a long list at any depth: the IMU's stream sits in meta.streams)
        if isinstance(v, list):
            return {"n": len(v)} if len(v) > 20 else v
        return {k: counted(x) for k, x in v.items()} if isinstance(v, dict) else v

    brief = counted({k: v for k, v in doc.items() if k != "extra"})
    brief["extra"] = counted(doc.get("extra") or {})
    score = (doc.get("meta") or {}).get("tracking") or {}
    line, mark = counts_line(score), stale_reads(score)
    return {**({"counts": line} if line else {}), **brief, **({"warning": mark} if mark else {}), "note": RUN_NOTE}


HELLO_BRIEF = ("machine", "kind", "home", "modes", "build")  # what an agent reads of hello (the rest is the pages': 14.7 KB, #793)


def hello_said(hello: dict, full: bool) -> dict:
    """What `hello` prints: HELLO_BRIEF, the rig, and the names of what was left out; `full`: every key but the verbs (2/3 of it: `verbs`
    lists them)."""
    doc = {k: v for k, v in hello.items() if k != "verbs"}
    if full or not (rest := sorted(set(doc) - set(HELLO_BRIEF))):
        return doc
    return {"rig": rig_of_hello(hello), **{k: doc[k] for k in HELLO_BRIEF if k in doc}, "omitted": rest, "note": "`hello --full` prints them"}


def readiness_holder(out: Any, mode: str | None, holder: str | None) -> Any:
    """`readiness` naming who is busy: its `busy` item says only that something runs; the lease line says whose and the way past (digest.way_out)."""
    if holder is None or not isinstance(out, dict):
        return out

    def named(view: dict) -> dict:
        missing = [{**m, "why": f"{m['why']}: {holder}"} if m.get("code") == "busy" else m for m in view.get("missing", [])]
        return {**view, "missing": missing} if "missing" in view else view

    return named(out) if mode else {**out, "modes": {m: named(v) for m, v in out.get("modes", {}).items()}}


def readiness_power(out: Any, mode: str | None, power: str, nxt: list) -> Any:
    """`readiness`'s answer (every mode's, or `mode`'s) with the drives in it: the hub lists move, stream and script as ok at any power (a page gates
    those buttons on the power itself), so off `on` they are not ok here and say why."""
    if power == "on" or not isinstance(out, dict):
        return out
    off = {"code": "power", "why": f"the machine is {power}" + (f": `{nxt[0]}` first" if nxt else "")}

    def gated(name: str, view: dict) -> dict:
        return {**view, "ok": False, "missing": [off, *view.get("missing", [])]} if name in DRIVES_ON else view

    return gated(mode, out) if mode else {**out, "modes": {m: gated(m, v) for m, v in out.get("modes", {}).items()}}
