"""A script run and a timed balance trial as the CLI runs them: waited for to their end, and what they did as the command's result (host/client/cli.py
dispatches here). A run prints its state until it ends and returns its score and recording; a trial holds the lease until its verdict."""

from __future__ import annotations

import json
import sys
import uuid

from control.balltests import SECS, START_S

from .api import Client, Refused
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


def run_script(c: Client, msg: dict, timeout: float) -> dict:
    """Start the script (the hub takes the plate home first) and print its state until it ends; a recorded one (a routine always is) is waited for until its file is written, and its name
    printed (`recorded.name`, the stamped one when `--record` gave none): the run is then read back exactly (`runs get NAME`)."""
    rec = msg.get("record")
    routine = msg.get("routine") is not None
    session = None  # the name of a session recording that holds an unnamed run (no bundle of its own)
    c.command(
        msg, lambda: c.frame()["host"]["script"] is not None, max(timeout, 180.0), stir=True
    )  # (judged and its way home certified first: s without a word of that work, not of all of it)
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
    return _run_ended(c, msg, rec, session, timeout)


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
            f"the run ended {recorded['ended']}, not done: {out.get('score', {}).get('secs', '?')} s of its script are recorded",
            result=out,
        )
    if (
        recorded is None and (power := c.frame()["host"]["power"])["state"] != "on"
    ):  # (no recording to say how it ended: the machine does, #870)
        raise Fail("failed", f"the run ended with the machine {power['state']}: {power['fault']}", result=out)
    return out


STILL_S = 0.2  # host s without progress that say a script stands (a paused one slows down for rigdata.EASE, its progress moving all the while)


def script_clock(c: Client, msg: dict, timeout: float) -> None:
    """`script pause` or `script resume`, sent, then waited for within `timeout` s: until the script's progress stands still, or moves again. The
    run itself is not waited for. TimeoutError when that does not come; a script that ends while it is being paused is a failure."""
    c.command(msg)
    stood: tuple[float, float] | None = None  # (its progress, the host time of the first frame that showed it)

    def there(f: dict) -> bool:
        nonlocal stood
        script = f["host"]["script"]
        if script is None:
            return True
        if stood is None:
            stood = script["elapsed"], f["t"]
        moved = script["elapsed"] != stood[0]
        if msg["action"] == "resume":
            return moved
        if moved:
            stood = script["elapsed"], f["t"]
        return f["t"] - stood[1] >= STILL_S

    if not c.wait_for(there, timeout):
        raise TimeoutError(f"script {msg['action']}: the script did not {msg['action']} within {timeout:g} s")
    if msg["action"] == "pause" and c.frame()["host"]["script"] is None:
        raise Fail("failed", "the script ended before the pause held it")


def timed_trial(msg: dict) -> bool:
    return msg["type"] == "mode" and msg.get("mode") == "balance" and ("secs" in msg or "test" in msg)


SETTLE_S = 5.0  # s the hub may take to let go of the balance mode after it has said the verdict
PUT_DOWN_S = 10.0  # s from a trial's end to its verdict, at most: the ball is brought to rest (host/session/modes.py END_S), the plate goes level


def run_trial(c: Client, msg: dict, timeout: float) -> dict:
    """A timed trial (`mode balance --secs`) or a ball test (`--test`): holds the lease until it ends, prints its verdict and checks, the ball's score as
    the hub measured it (`score`: host/base/tracking.py ball_score) and the recording, when asked. The hub says every trial's verdict to every client
    (the one this start replaced, another client's), so its own is told by the id the command gave."""
    rec, mine = msg.get("record"), uuid.uuid4().hex
    mark = len(c.trials)

    def own() -> list[dict]:
        return [
            t for t in c.trials[mark:] if t.get("id", mine) == mine
        ]  # (no `id` at all: a hub older than this client)

    lasts = float(msg["secs"]) if "secs" in msg else START_S + SECS
    wait = lasts + PUT_DOWN_S + max(timeout, 180.0)  # (the way home is certified first)
    c.command({**msg, "id": mine}, lambda: bool(own()), wait)
    c.wait_for(
        lambda f: f["host"]["mode"] != "balance", SETTLE_S
    )  # (the verdict comes a tick before the mode lets go: the state printed after it says busy)
    c.let_go()
    trial = {k: v for k, v in own()[0].items() if k != "id"}
    out: dict = {"trial": trial, "score": trial.pop("score", None)}
    if recorded := attach_recording(
        c, out, rec, timeout
    ):  # (the verdict is in `trial` already: a recording that never comes does not take it away)
        out["recorded"] = plate_brief(recorded)
    if not trial["ok"]:
        raise Fail("failed", f"the trial did not pass: {_why(trial)}", result=out)
    return out


def _why(trial: dict) -> str:
    """Why a trial did not pass: a ball test's own line, else the checks that are not ok."""
    if (test := trial.get("test")) is not None:
        return test["said"]
    bad = "; ".join(f"{k['name']} {k['value']} (needs {k['limit']})" for k in trial["checks"] if not k["ok"])
    return bad or "no check says why"
