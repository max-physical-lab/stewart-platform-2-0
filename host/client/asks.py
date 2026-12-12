"""An answered verb's ask (host/client/cli.py): the wait it is given, and what of its answer an agent is shown."""

from __future__ import annotations

from typing import Any

from .api import Client

COMPILE_WAIT_S = 250.0  # s a `routines compile` may go without a word from the host (its walk's progress stirs the wait, Client.wait_until); the host answers one whose worker is silent COMPILE_S = CERTIFY_S = 120 s (host/served/realroutines.py), and that answer is the reason a compile fails
ESP_FLASH_S = 120.0  # s an `esp flash` may take (espflash.flash: ~15 s to send, BOOT to answer; a resend costs STALL)


def ask(c: Client, msg: dict, timeout: float) -> object:
    from tools.estimate import timed  # the verb's estimate before it runs, and its run recorded (tools/estimate.py)

    label = " ".join(str(msg[k]) for k in ("type", "action") if msg.get(k))
    wait = timeout
    if msg.get("action") == "flash":
        wait = max(timeout, ESP_FLASH_S)
    elif (msg["type"], msg.get("action")) == ("routines", "compile"):
        wait = max(timeout, COMPILE_WAIT_S)
    got = timed(f"client {label}", lambda: c.ask(msg, wait))
    if (
        label == "routines compile" and isinstance(got, dict) and isinstance(got.get("plot"), dict)
    ):  # (the page's plot data is 9/10 of the answer: not an agent's)
        got = {**got, "plot": {"omitted": "the control page's plot data", "samples": len(got["plot"].get("t") or [])}}
    if label == "routines list" and isinstance(got, dict) and not got.get("routines"):
        got = {
            **got,
            "note": "no routine is saved here: `routines compile GEN --params '{}'` (GEN: see its --help) answers an id, `routines save NAME --compiled ID` keeps it, `run --routine NAME` plays it",
        }
    return got


RUN_NOTE = (
    "the recording's sample arrays are left out (`--out FILE` writes the whole document). meta.ended = `done`: it ran to its end; anything else is why it stopped "
    "(a guard trip or fault says so there, and in meta.events, the session's event log lines it kept; both empty/done = nothing tripped). meta.tracking = its score (host/base/tracking.py); "
    "meta.loop = the 800 Hz loop: overruns = ticks that started over a period late, late_by = what held the tick before, lock (a command or plan held it), work (its own computing) or wake (the OS did not run it in time); skipped = ticks never run"
)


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
    return {**brief, "note": RUN_NOTE}
