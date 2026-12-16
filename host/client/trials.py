"""A script run and a timed balance trial as the CLI runs them: waited for to their end, and what they did as the command's result (host/client/cli.py
dispatches here). A run prints its state until it ends and returns its score and recording; a trial holds the lease until its verdict, with the
client's own disturbances of the ball when asked."""

from __future__ import annotations

import json
import math
import sys
from collections.abc import Callable

from .api import SETTLE, Client, Refused
from .digest import busy, way_out
from .envelope import Fail
from .reasons import counts_line, stale_reads


def claim_for(c: Client, verb: str, timeout: float, doing: str) -> None:
    """The claim a lease verb sends first, named `doing` to the other pages. Refused: the refusal is of `verb` (what was typed, not the claim), and
    says who holds the lease and the way past it."""
    c.doing = doing
    try:
        _claim_when_free(c, timeout)
    except Refused as e:
        raise Refused("; ".join(filter(None, (str(e), way_out(c.frame(), c.you, c.who)))), re=verb, code=e.code) from e


def _claim_when_free(c: Client, timeout: float) -> None:
    """The claim, sent once more when the holder drives nothing and its lease lapses: a `run` stops renewing at its script's end and then only reads
    its recording. A holder that renews, or drives, keeps it, and the first refusal stands."""
    try:
        c.claim(timeout)
    except Refused:
        f = c.frame()
        ttl = (f.get("lease") or {}).get("ttl") or 0.0
        if (
            f["host"].get("script")
            or busy(f["host"])
            or not c.wait_for(lambda f: not (f.get("lease") or {}).get("ttl"), ttl + 0.5)
        ):
            raise
        c.claim(timeout)


def _recording_of(f: dict) -> dict | None:
    return f["host"].get("recording")  # {name, kind: script | session, t}: what the host says it is recording now


def attach_recording(c: Client, out: dict, rec: str | None, timeout: float) -> dict | None:
    """The recording `rec` the host said it wrote (its `recorded` message), into `out["recorded"]`, and returned. A recording that does not come is a
    field of the result (`recorded: null`, `recorded_why`), never the command's outcome: the verdict it came with is already known (#636)."""
    if rec is None:
        return None
    try:
        got = c.wait_recorded(rec, max(timeout, 60.0))
    except (TimeoutError, Refused) as e:
        out.update(recorded=None, recorded_why=str(e))
        return None
    out["recorded"] = got
    return got


def plate_brief(recorded: dict) -> dict:
    """A trial's recording as its reply says it: the name to read it back by and the plate's two numbers. The verdict of a trial is its ball's
    (`score`), and 1.5 KB of read ages behind it pushed it out of a reader's view; `runs get NAME` keeps all of them."""
    if not (score := recorded.get("tracking")):
        return recorded
    brief = {k: score[k] for k in ("track_mm", "track_deg") if k in score}
    if line := counts_line(score):
        # (a trial is judged by its `checks`, whose `overrun` has its own ceiling; this line is about the two numbers beside it, #606)
        brief["counts"] = (
            line
            if line.startswith("yes")
            else f"of track_mm/track_deg here, not the trial's verdict (`checks`): {line}"
        )
    if mark := stale_reads(score):
        brief["warning"] = mark
    return {**recorded, "tracking": brief}


NOT_HOME = "Move home first"  # (host/served/realscripts.py HOME_WAY: a routine refused only for where the plate is)


def _send_run(c: Client, msg: dict, timeout: float, go_home: Callable[[], dict] | None) -> dict | None:
    """The script command. A routine refused because the plate is not at home goes there first, by `go_home` (`move --target home`, that very path: the
    hub's move under its own gates), and is sent once more; a move refused or short, or a Stop pressed on the way, ends it with no run. -> the way
    home's {outcome, T, pose} (None: there was none)."""

    def send() -> None:
        c.command(msg, lambda: c.frame()["host"]["script"] is not None, max(timeout, 30.0))

    try:
        send()
        return None
    except Refused as e:
        if go_home is None or NOT_HOME not in str(e):
            raise
    try:
        moved = go_home()
    except Refused as e:
        raise Refused(f"not started: the move home first was refused: {e}", re=e.re, code=e.code) from e
    except Fail as e:
        raise Fail(e.code, f"not started: the move home first failed: {e.message}", e.result, **e.extra) from e
    went = {k: moved[k] for k in ("outcome", "T", "pose") if k in moved}
    if (c.frame(fresh=True)["host"].get("moved") or {}).get("stopped"):
        raise Fail(
            "failed",
            "a Stop was pressed on the way home: the routine was not started",
            result={"moved_home_first": went},
        )
    try:
        send()
    except Refused as e:
        raise Refused(f"moved home first, then not started: {e}", re=e.re, code=e.code) from e
    return went


def run_script(c: Client, msg: dict, timeout: float, go_home: Callable[[], dict] | None = None) -> dict:
    """Start the script (from home: _send_run) and print its state until it ends; a recorded one (a routine always is) is waited for until its file is written, and its name
    printed (`recorded.name`, the stamped one when `--record` gave none): the run is then read back exactly (`runs get NAME`)."""
    rec = msg.get("record")
    routine = msg.get("routine") is not None
    session = None  # the name of a session recording that holds an unnamed run (no bundle of its own)
    went = _send_run(c, msg, timeout, go_home)
    while True:
        f = c.frame()
        if rec is None and routine and (r := _recording_of(f)) is not None:
            rec, session = (r["name"], None) if r["kind"] == "script" else (None, r["name"])
        if f["host"]["script"] is None:
            break
        print(
            json.dumps(f["host"]["script"]), file=sys.stderr, flush=True
        )  # (progress: stdout is the one result document, #791)
        if c.wait_for(lambda f: f["host"]["script"] is None, 1.0):
            break
    said = {} if went is None else {"moved_home_first": went}
    try:
        return {**said, **_run_ended(c, msg, rec, session, timeout)}
    except Fail as e:  # (a run that did not play out still says the plate was moved for it)
        e.result = {**said, **e.result} if isinstance(e.result, dict) else e.result
        raise


def _run_ended(c: Client, msg: dict, rec: str | None, session: str | None, timeout: float) -> dict:
    """A script's end as the command's result: its score and recording; one that did not play out (a Stop, a fault, a lost lease) is a failure that keeps them."""
    c.let_go()  # (the script is over: the wait for its recording reads only, and holds no one else off, #840)
    out: dict = {"done": msg.get("routine") or msg.get("name"), **({"session_recording": session} if session else {})}
    recorded = attach_recording(c, out, rec, timeout)
    if recorded and recorded.get("tracking"):
        score = recorded["tracking"]  # (the recording's own: host/base/tracking.py, once, at its export)
        if line := counts_line(score):
            out = {"counts": line, **out}  # (first: whether the numbers below count, without reading the score for it)
        out["score"] = score
        if mark := stale_reads(score):
            out["warning"] = mark
    if recorded and recorded.get("ended") not in (None, "done"):
        raise Fail(
            "failed",
            f"the run ended {recorded['ended']}, not done: it stopped after {out.get('score', {}).get('secs', '?')} s of its script",
            result=out,
        )
    if (
        recorded is None and (power := c.frame()["host"]["power"])["state"] != "on"
    ):  # (no recording to say how it ended: the machine does, #870)
        raise Fail("failed", f"the run ended with the machine {power['state']}: {power['fault']}", result=out)
    return out


def timed_trial(msg: dict) -> bool:
    return msg["type"] == "mode" and msg.get("mode") == "balance" and "secs" in msg


DISTURB_OUT = 1.2  # s the target stays out before it comes back to the centre
DISTURB_MIN = 4.0  # s: the shortest period (the way out, then a way back long enough to measure)
DISTURB_RADII = (40.0, 60.0, 80.0)  # mm, in turn (the reach is 105: host/served/realtarget.py)
GOLDEN_DEG = 137.508  # successive directions spread round the circle, the same sequence every run


def disturbance(n: int) -> tuple[float, float]:
    """Where the n-th disturbance sends the ball (mm, plate)."""
    a, r = math.radians(n * GOLDEN_DEG), DISTURB_RADII[n % len(DISTURB_RADII)]
    return round(r * math.cos(a), 1), round(r * math.sin(a), 1)


def disturb_loop(
    c: Client, every: float, over: Callable[[], bool], home: tuple[float, float] = (0.0, 0.0), stay: bool = False
) -> None:
    """Until the trial is over, every `every` s: `target` out to the next point, DISTURB_OUT s later back to `home` (the trial's own point, `at`; the centre when none). The law itself
    takes the ball out and recovers it: nothing moves the plate but the running Balance. `stay`: each point is held till the next one (the step
    test: host/base/tracking.py step_score reads each), no way back."""
    n = 0
    while not c.wait_until(over, every - (0.0 if stay else DISTURB_OUT)):
        try:
            x, y = disturbance(n)
            c.command({"type": "target", "x": x, "y": y})  # (returns after SETTLE s without a refusal)
            if not stay:
                c.wait_until(over, DISTURB_OUT - SETTLE)
                c.command({"type": "target", "x": home[0], "y": home[1]})
        except Refused:
            if not over():  # (the trial ended between the wait and the send: nothing to push any more)
                raise
        n += 1


SETTLE_S = 5.0  # s the hub may take to let go of the balance mode after it has said the verdict


def run_trial(c: Client, msg: dict, timeout: float, disturb: float | None = None, stay: bool = False) -> dict:
    """A timed trial (`mode balance --secs`): holds the lease until it ends, prints its verdict and checks, the ball's score as the hub
    measured it (`score`: host/base/tracking.py ball_score) and the recording, when asked.
    `disturb`: push the ball off and let the trial recover it, every `disturb` s (`disturb_loop`; `stay`: each point held, not brought back)."""
    mark, rec = len(c.trials), msg.get("record")
    wait = float(msg["secs"]) + max(timeout, 180.0)  # (the way home is certified first)

    def over() -> bool:
        return len(c.trials) > mark

    if disturb is None:
        c.command(msg, over, wait)
    else:
        c.command(msg, lambda: over() or c.frame()["host"]["mode"] == "balance", wait)
        at = msg.get("at") or (0.0, 0.0)
        disturb_loop(c, disturb, over, (float(at[0]), float(at[1])), stay)
        if not c.wait_until(over, wait):
            raise TimeoutError(f"the trial did not end within {wait:g} s")
    c.wait_for(
        lambda f: f["host"]["mode"] != "balance", SETTLE_S
    )  # (the verdict comes a tick before the mode lets go: the state printed after it says busy)
    c.let_go()
    trial = dict(c.trials[mark])
    out: dict = {"trial": trial, "score": trial.pop("score", None)}
    if recorded := attach_recording(
        c, out, rec, timeout
    ):  # (the verdict is in `trial` already: a recording that never comes does not take it away)
        out["recorded"] = plate_brief(recorded)
    if not trial["ok"]:
        bad = "; ".join(f"{k['name']} {k['value']} (needs {k['limit']})" for k in trial["checks"] if not k["ok"])
        raise Fail("failed", f"the trial did not pass: {bad or 'no check says why'}", result=out)
    return out
