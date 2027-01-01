"""What a page's first use would otherwise build, built while the hub builds its session: the page's loading screen says each step
(hwc.serve.warming; host/base/progress.py REAL). User 11-30: the first Go, the first stream felt stuck; measured on a cold emu hub (felix,
21a0827d): the first target check 5.80 s (later ones 0.015 s), the first Go 4.98 s (0.10 s), the first stream 2.87 s (0.28 s). Each was
a process or a model built on first use; each is built here instead:

    drive models    host/rules/dynamics.py model_for: the one compiled model every planner, stream filter and mode copies (1.4 s)
    stream filter   host/rules/streambudget.py stream_filter, stepped once: its budget and its kernels (a stream start then builds its own
                    in milliseconds)
    planner         host/served/certjobs.py Walks: its own process (collider, kernels, drive model: 11.65 s cold), and one plan_home through it

The first two run in this process before the link opens: the tick starts with the link, and compute here would starve it (the twin is
built there for the same reason). The planner builds in its own process meanwhile; the build waits for its first plan at the end. The
target check's worker is not built here: it is lazy and ends when idle (host/tools/inspect.py), so its first question after a quiet spell
pays its start (5.80 s cold, 11-30) for the ~295 MB it does not hold meanwhile (oscar 12-10). A warm-up that fails is said and skipped: the first
use retries it then, as before."""

from __future__ import annotations

import logging
import traceback

from hwc.ops import jsonlog
import numpy as np

from host.base import progress
from ..safety import certify

PLAN_S = 120.0  # s the build waits for the planner's first plan (felix loaded: a cold one 11.7 s; past it the first Go waits the rest)


def models(rig: dict, rate: float) -> None:
    """The in-process models, before the link opens."""
    from host.rules.dynamics import model_for  # lazy: defers coal/mujoco/numba/scipy
    from host.rules.streambudget import stream_filter  # lazy: defers coal/mujoco/numba/scipy

    progress.step(progress.DRIVE_MODELS)
    _try("drive models", lambda: model_for(rig))
    progress.step(progress.STREAM_FILTER)

    def step_once() -> None:
        f = stream_filter(rig, rate)
        f.set(np.zeros(6))
        f.at(1.0 / rate)

    _try("stream filter", step_once)


def planner(session):
    """The planner's process started now (it builds on its own); -> wait(): the build's last step, its first plan through it."""
    first = []

    def start() -> None:
        p = session.ready()[0]
        home = np.asarray(p.home, float).tolist()
        first.append(certify.planner(p.signature).call("plan_home", home, home, session.runner.rate, p.rig))

    _try("planner", start)

    def wait() -> None:
        progress.step(progress.PLANNER)
        if first:
            _try("planner", lambda: first[0].result(PLAN_S))

    return wait


def _try(what: str, fn) -> None:
    try:
        fn()
    except Exception as e:  # noqa: BLE001 a warm-up only: the first use retries it (and says why it cannot)
        jsonlog.event(
            logging.getLogger(__name__),
            logging.WARNING,
            "warmup_not_built",
            f"warm-up: {what} not ready ({type(e).__name__}: {e}); its first use retries it",
        )
        traceback.print_exc()
