"""The two helpers of tests/test_run_replaced_emu.py, for a run on the code before it."""

from host import client as hc
from tests.realws import until
from tests.test_real_client import client_url, enable_when_allowed, off_loop


async def _leader(c, live) -> hc.Client:
    live.stage_max = "S1"
    cl = await off_loop(hc.Client, client_url(c))
    await off_loop(cl.claim)
    await enable_when_allowed(cl)
    return cl


async def _trial(cl, live, name: str) -> None:
    before = live.trials.trial
    msg = {"type": "mode", "mode": "balance", "secs": 60, "record": name}
    await off_loop(cl.command, msg, lambda: live.trials.trial is not None and live.trials.trial is not before, 120.0)
    host, t0 = live.session.host, live.trials.trial.t0
    await until(lambda: host.t > t0 + 3.0 and host.mode.approach is None, 120)
