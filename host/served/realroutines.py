"""The `routines` verb on Stewart: the shared registry (hwc.serve.routines.registry: single-flight compiles per page, the cache `save` stores from)
with this machine's judge. A generator and its parameters are compiled and walked about the machine's home in the certify worker
(host/served/certjobs.py routine_compile), and the routine is stamped with this hub's conditions (host/routines/compiled.py): a Run under the same
conditions reads the stamp and walks nothing (else it judges the table again: host/served/realscripts.py), and a recompile for another setup is another
routine (another id), saved beside the first, which is never changed.

The worker's cancel is an id high-water mark (host/base/worker.py): cancelling a call fails every queued call below it. So a compile never cancels,
and never reads that mark as its own cancel (its walk is not cancellable); a compile the mark passed while it queued is told `interrupted`
(ask again), not refused as if the parameters were wrong. A compile is waited for while its worker talks (COMPILE_S of silence: stuck); a worker stuck in it is restarted, which fails
only the stuck call and keeps what is queued behind it."""

from __future__ import annotations

import math
from typing import Any

import numpy as np
from hwc.serve.routines import registry
from hwc.serve.routines.generators import catalogue
from hwc.serve.routines.model import Routine

from core import paths
from host import routines
from host.base import worker
from host.routines import compiled
from host.safety.accel import A_PLAN
from host.session.policy import CERTIFY_S

from ..safety import certify
from . import routinebook

COMPILE_S = CERTIFY_S  # s a compile's worker may say nothing before it is restarted (worker.CallFuture.answer): its walk tells its progress, so a long one is not cut (#416: a 120 s six-component sweep walked 150 s on felix, 220 s on a loaded oscar)


def build(live: Any, gen: str, params: dict, progress=None) -> registry.Built:
    """Generator `gen` with `params` compiled and walked in the certify worker about this hub's home, and stamped with this hub's conditions: the one
    compile. ValueError: the parameters, a worker that is stuck, or a Stop that passed the call while it waited (`registry.Interrupted`)."""
    s = live.session
    p = s.ready()[0]
    walks = certify.planner(p.signature)
    rate = s.runner.rate
    f = walks.call("routine_compile", gen, params, np.asarray(p.home, float).tolist(), rate, progress=progress)
    try:
        got = f.answer(COMPILE_S)
    except TimeoutError:
        restarted = not f.done() and walks.running == f.id
        if restarted:
            walks.restart()
        raise ValueError(
            f"not compiled: the certify worker said nothing for {COMPILE_S:g} s ({'stuck in it: restarted' if restarted else 'stuck in the call before it'})"
        ) from None
    except ValueError as e:
        if str(e) == worker.NOT_STARTED:
            raise registry.Interrupted("a Stop passed it while it waited: ask again") from e
        raise
    r = Routine(np.asarray(got["samples"], "<i4"), got["dt_us"])
    stamp = compiled.stamp_of(compiled.conditions(p.signature, rate, p.home), got["check"])
    return registry.Built(r, got["recipe"], got["roundtrip"], stamp)


def facts(b: registry.Built) -> dict:
    """This machine's part of a compile's answer: the stamp's conditions in a line and its check, the verdict a Run is held to (it is run as it is, and for
    this machine only)."""
    check = b.stamp["check"]
    peak, accel, cap = check["peak"], check["accel"], check["cap"]
    amp_max = None
    if (
        check["bad"] is None and peak > 0
    ):  # (the crank's peak and acceleration scale with the amplitudes, the first about linearly: an estimate for the next compile, which settles it)
        floor = (
            math.floor(1000 * min(1.0, cap / peak, A_PLAN / accel if accel > 0 else 1.0)) / 1000
        )  # (rounded down: the scale shown is one a compile is not refused at)
        amp_max = floor if floor > 0 else None  # (none: not even 0.001 is within the crank's limits)
    return {"conditions": compiled.brief(b.stamp), "check": {**check, "ampMax": amp_max, "accelCap": A_PLAN}}


def desk(live: Any) -> registry.Registry:
    """This hub's routines (host/served/reallive.py keeps it)."""
    return registry.Registry(
        registry.Desk(
            out=lambda msg: live._out(msg),
            shelf=routines.shelf,
            build=lambda gen, params, progress: build(live, gen, params, progress),
            facts=facts,
            catalogue=routinebook.catalogue,
            described=routinebook.described,
            changed=lambda: live._out(
                routinebook.message()
            ),  # (every page's catalogue: the Recorder lists the routine as unrun)
        )
    )


def verb(live, page, msg: dict) -> None:
    """The handler of the `routines` rows (host/served/realcmd.py REAL_HANDLERS): the hub's registry runs the action."""
    if msg.get("action") == "compile":
        live.session.ready()  # (the motion space the check walks, built here if it is not yet)
    live.routines.verb(page, msg)


def hello(live) -> dict:
    """hello.generators (every generator's parameters, for the page's form) and hello.routinesDir (where routines are kept)."""
    return {"generators": catalogue(routines.generators()), "routinesDir": str(paths.routines_dir())}
