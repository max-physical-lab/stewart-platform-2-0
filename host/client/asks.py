"""An answered verb's ask (host/client/cli.py): the wait it is given, and what of its answer an agent is shown."""

from __future__ import annotations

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
