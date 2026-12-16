"""An answered verb's ask (host/client/cli.py): the wait it is given, and what of its answer an agent is shown."""

from __future__ import annotations

import json
import math
import urllib.error
import urllib.request
from typing import Any, cast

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
    {
        ("sense", None),
        ("ladder", "status"),
        ("runs", "list"),
        ("runs", "delete"),
        ("routines", "list"),
        ("routines", "get"),
        ("routines", "save"),
        ("routines", "delete"),
        ("routines", "compile"),
    }
)  # no estimate line: answered at once, or (compile) the time is the prediction's, which says its own (host/client/prediction.py)

DRIVES_ON = ("move", "stream", "script")  # modes whose verbs need the drives on, which hello.readiness does not say
WAIT_STATES = (
    "on",
    "off",
    "stopped",
    "fault",
    "ball_at_rest",
    "idle",
)  # what `wait` takes: the power states, the ball's rest, no motion (Client.wait)


def wait_late(c: Client, state: str, timeout: float, t0: float | None = None) -> str:
    """Why `wait STATE` timed out, in what the last frame says, and the command that gets there. `t0`: state.t when the wait began, which gives the
    machine's pace against wall time, so a running script's time left becomes a --timeout."""
    f = c.frame()
    motion = ball_motion(f) if state == "ball_at_rest" else None
    what = (
        f"the ball was still moving ({motion})"
        if motion is not None
        else "still moving"
        if state == "idle"
        else f"not {state}"
    )
    said = [
        f"{what} after {timeout:g} s of wall clock (state.t runs at the machine's own pace, slower than wall time under load; it stands still while the world is paused)"
    ]
    h = f["host"]
    said.append(
        _longer(h.get("script"), f.get("t"), t0, timeout) if state != "ball_at_rest" else "`--timeout S` waits longer"
    )
    if state == "stopped":
        power = (h.get("power") or {}).get("state")
        said.append(
            f"`stopped` is the drives' power state (now {power}; `power stop` makes it), not the end of a motion: `wait idle` waits for that"
        )
    if state == "on" and (
        way := (h.get("power") or {}).get("next")
    ):  # (waiting does not turn drives on: a command does)
        said.append(f"waiting alone does not turn the drives on: `{way[0]}`")
    elif state not in ("idle", "stopped") and busy(h):
        said.append(f"a {h['mode']} is still under way: `wait idle` waits for its end")
    if holder := way_out(f, c.you, c.who):
        said.append(holder)
    return "; ".join(said)


def new_emulator(c: Client, timeout: float) -> dict:
    """`sim kind` and `sim reset` open a new emulator and the hub answers at once: the command ends when the new one is up, so the next finds it."""
    if not c.wait_for(lambda f: f["host"]["power"]["state"] != "fault", timeout):
        raise TimeoutError(f"the new emulator is not up after {timeout:g} s: {c.frame()['host']['power'].get('fault')}")
    return {
        "note": "a new emulator is up: its drives are stopped (`power enable`) and there is no ball (`sim place`); nothing of the world before it is left"
    }


def _longer(script: dict | None, t: float | None, t0: float | None, timeout: float) -> str:
    """What to give --timeout: the running script's time left, at the pace state.t ran while we waited."""
    left = script["T"] - script["elapsed"] if script and "T" in script and "elapsed" in script else 0.0
    if left <= 0:
        return "`--timeout S` waits longer"
    pace = (t - t0) / timeout if t is not None and t0 is not None else 0.0
    said = f"the script has {left:.0f} s of state.t left"
    return (
        f"{said}: `--timeout {math.ceil(1.2 * left / pace)}` covers it"
        if pace > 0
        else f"{said}: `--timeout S` waits longer"
    )


class Unsaid(float):
    """`--timeout`'s default, told apart from the same number said on the command line (`wait idle`)."""


def _elapsed(c: Client) -> float | None:
    """How far the running script is; None: no script."""
    return (c.frame()["host"].get("script") or {}).get("elapsed")


def wait_answer(c: Client, ns: Any) -> object:
    """`wait STATE`: until the machine is; for the ball's rest, the answer says when (state.t) it came to rest, BALL_REST_HOLD_S before `wait` returned.
    `wait idle` with no `--timeout` of its own goes on as long as a running script goes on: the refusals say `wait idle`, so that has to do it (#1210)."""
    t0 = c.frame().get("t")
    seen, waited = _elapsed(c), ns.timeout
    while not c.wait(ns.state, ns.timeout):
        now = _elapsed(c)
        if not (
            ns.state == "idle" and isinstance(ns.timeout, Unsaid) and now is not None and (seen is None or now > seen)
        ):
            raise Fail("timeout", wait_late(c, ns.state, waited, t0))
        seen, waited = now, waited + ns.timeout
    return {"ball_at_rest_since_t": c.rest_since, "seen_moving": c.rest_moving} if ns.state == "ball_at_rest" else None


NO_END = "unknown: the recording holds no end (cut off, or older than the field)"


def tripped(got: dict) -> dict:
    """`runs list` with each run's `trip`: null when it ran to its end, else `ended`'s words (a guard trip or a fault ends a run); no end line: `NO_END`."""
    return {
        **got,
        "runs": [
            {**r, "trip": None if r.get("ended") == "done" else r.get("ended") or NO_END} for r in got.get("runs", [])
        ],
    }


def _listed(label: str, got: dict) -> dict:
    """`runs list` and `routines list` with the runs' trips, and what to do when no routine is saved."""
    if label == "runs list":
        got = tripped(got)
    if label == "routines list" and not got.get("routines"):
        got = {
            **got,
            "note": "no routine is saved here: `routines compile GEN --params '{}'` (GEN: see its --help) answers an id, `routines save NAME --compiled ID` keeps it, `run --routine NAME` plays it",
        }
    return got


COMPILED_NOTE = "`routines compile ... --save NAME` keeps it in one command, or `routines save NAME --compiled <id>` (check.bad null: it may run); `peak` is the farthest each axis gets from home (x y z mm, roll pitch yaw deg), without sign"


def runs_picked(got: dict, name: str | None = None, last: float | None = None) -> dict:
    """`runs list --name/--last`: the runs asked for (they come newest first), without the routines (`routines list` has them)."""
    if name is None and last is None:
        return got
    runs = [r for r in got.get("runs", []) if name is None or name in str(r.get("name", ""))]
    if last is not None:
        runs = runs[: max(0, int(last))]
    return {"runs": runs, "of": len(got.get("runs", []))}


def _existing(c: Client, msg: dict, why: str, timeout: float) -> dict:
    """A refused `routines save` whose routine is saved already: that is the save's answer (the same content is one routine), else the refusal stands."""
    if (twin := saved_as(why)) is None:
        raise Refused(why, re="routines")
    note = f"this compiled routine is saved as {twin!r} already: nothing new is stored"
    if twin != msg.get("name"):
        note += f" and there is no {msg.get('name')!r}; `run --routine {twin}` plays it"
    return {"name": twin, "id": msg.get("compiled"), "note": note}


def _keep(c: Client, got: dict, predicted: dict | None, name: str, tol: float | None, timeout: float) -> dict:
    """`routines compile --save NAME`: what this compile answered is saved if it may run and, with `--tol`, is predicted to hold it: {saved} or {not_saved}."""
    check = got.get("check")
    if not check or check["bad"] is not None:
        return {"not_saved": "the routine may not run (`check.bad`)"}
    if tol is not None and (predicted or {}).get("holds") is not True:
        return {
            "not_saved": f"not predicted to hold --tol {tol:g} mm (`predicted`); `routines save NAME --compiled <id>` keeps it anyway"
        }
    msg = {"type": "routines", "action": "save", "name": name, "compiled": got["id"]}
    try:
        try:
            done = cast(dict, c.ask(msg, timeout))
        except Refused as e:
            done = _existing(c, msg, str(e), timeout)
    except Refused as e:
        return {"not_saved": str(e)}
    return {"saved": done["name"], **({"save_note": done["note"]} if "note" in done else {})}


def _shown(label: str, got: object, opts: dict) -> object:
    """An answer with what the command line adds to it (what of it is printed: host/client/brief.py)."""
    if not isinstance(got, dict):
        return got
    if label in ("runs list", "routines list"):
        got = _listed(label, got)
    if label == "runs list":
        return runs_picked(got, opts.get("name"), opts.get("last"))
    if label == "routines compile":
        if isinstance(
            got.get("plot"), dict
        ):  # (the page's plot data is 9/10 of the answer: not an agent's, with `--full` either)
            got = {
                **got,
                "plot": {"omitted": "the control page's plot data", "samples": len(got["plot"].get("t") or [])},
            }
        return {**got, "note": COMPILED_NOTE}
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
        got = (
            c.ask(msg, wait)
            if (msg["type"], msg.get("action")) in QUICK
            else timed(f"client {label}", lambda: c.ask(msg, wait))
        )
    except Refused as e:
        if label != "routines save":
            raise
        return _existing(c, msg, str(e), timeout)
    return _added(c, msg, label, got, _shown(label, got, opts), opts, timeout, wait)


def picture(url: str, out: str, timeout: float) -> dict:
    """The hub's camera picture now (camd's, proxied: /api/camera/snap) saved to `out`: {written, bytes}, or {why}."""
    try:
        with urllib.request.urlopen(url.rstrip("/") + "/api/camera/snap", timeout=timeout) as resp:
            data = resp.read()
    except urllib.error.HTTPError as e:  # (camd down or no picture: the proxy says which in its body)
        try:
            return {"why": json.loads(e.read()).get("msg") or str(e)}
        except (ValueError, AttributeError):
            return {"why": str(e)}
    except OSError as e:
        return {"why": f"the hub did not answer: {e}"}
    try:
        with open(out, "wb") as f:
            f.write(data)
    except OSError as e:
        return {"why": f"--out {out}: {e.strerror or e}"}
    return {"written": out, "bytes": len(data)}


def _added(
    c: Client, msg: dict, label: str, got: object, shown: object, opts: dict, timeout: float, wait: float
) -> object:
    """What the command line adds to an answer by asking once more: a compile's prediction, `sense`'s picture."""
    if not isinstance(shown, dict):
        return shown
    if label == "routines compile" and isinstance(got, dict):
        out = dict(shown)
        if (predicted := of_compile(c, msg, got, opts.get("tol"), wait, timeout)) is not None:
            out["predicted"] = predicted
        if name := opts.get("save"):
            out |= _keep(c, got, predicted, name, opts.get("tol"), timeout)
            if "saved" in out:
                del out["note"]  # (it says how to save)
        return out
    if label == "sense" and (out := opts.get("out")):
        return {**shown, "picture": picture(c.url, out, timeout)}
    return shown


RUN_NOTE = (
    "the sample arrays are left out (`--out FILE` writes the whole document). meta.ended = `done`: it ran to its end; anything else is why it stopped "
    "(a guard trip or fault says so there and in meta.events). meta.tracking = its score; meta.loop = the 800 Hz loop's overruns. `--full` prints both whole"
)


def route_brief(path: str, doc: Any, full: bool) -> Any:
    """What of a route's answer is printed: all of it with `--full`, else a recording without its sample arrays, frames without what only the page draws."""
    if full:
        return doc
    if not (path.endswith("/frames") and isinstance(doc, dict) and isinstance(doc.get("frames"), list)):
        return run_brief(path, doc)
    rows = [
        {
            "t": f["t"],
            "setpoint": f["host"]["setpoint"],
            "pose": f["host"]["pose"],
            **({"script_s": s["elapsed"]} if (s := f["host"].get("script")) else {}),
        }
        for f in doc["frames"]
    ]
    return {
        **doc,
        "frames": rows,
        "note": "`--full` prints each frame whole, as the page gets it (joint vectors, power, lease: KB each)",
    }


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


HELLO_BRIEF = (
    "machine",
    "kind",
    "home",
    "modes",
    "build",
)  # what an agent reads of hello (the rest is the pages': 14.7 KB, #793)


def hello_said(hello: dict, full: bool) -> dict:
    """What `hello` prints: HELLO_BRIEF, the rig, and the names of what was left out; `full`: every key but the verbs (2/3 of it: `verbs`
    lists them)."""
    doc = {k: v for k, v in hello.items() if k != "verbs"}
    if full or not (rest := sorted(set(doc) - set(HELLO_BRIEF))):
        return doc
    return {
        "rig": rig_of_hello(hello),
        **{k: doc[k] for k in HELLO_BRIEF if k in doc},
        "omitted": rest,
        "note": "`hello --full` prints them",
    }


def readiness_holder(out: Any, mode: str | None, holder: str | None, what: str | None = None) -> Any:
    """`readiness` naming what is busy and whose: its `busy` item says only that something runs; `what` is the motion (digest.busy_why), the lease
    line says whose and the way past (digest.way_out)."""
    said = [x for x in (what, holder) if x]
    if not said or not isinstance(out, dict):
        return out

    def named(view: dict) -> dict:
        missing = [
            {**m, "why": ": ".join([m["why"], *said])} if m.get("code") == "busy" else m
            for m in view.get("missing", [])
        ]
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
