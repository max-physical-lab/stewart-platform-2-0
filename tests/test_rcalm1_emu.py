"""Review of #1936 (never merged): a Balance through the real hub on the emulator while the daemon's streams are cut on their way to the host."""

from __future__ import annotations

import math
import random

import numpy as np
import pytest

from host.session.host import Hold

from tests import built
from tests.realws import run, until
from tests.test_balance_ending_emu import balancing


@pytest.fixture(autouse=True)
def _here(monkeypatch, tmp_path):
    built.ball_lag_path()
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    monkeypatch.setenv("SP2_CALIBRATION", str(tmp_path / "cal.json"))


CASES = {"whole": (0.0, 0.0), "tape cut": (1.0, 0.0), "tape cut, telemetry 30% lost": (1.0, 0.3), "tape cut, telemetry 70% lost": (1.0, 0.7), "both cut": (1.0, 1.0)}


@pytest.mark.parametrize("case", CASES)
def test_cut(case):
    tape, telem = CASES[case]
    rnd = random.Random(1)

    async def go():
        async with balancing(12.0, at=[60, 0]) as (live, _a, b, mode):
            s = live.session
            host, clock = s.host, s.clock
            tr = live.trials.trial
            await until(lambda: host.t >= tr.t0 + 4.0, 200)
            u0, client = getattr(host, "unposed", 0), s.machine.client
            on_tape, on_telemetry = client._on_tape, client._on_telemetry
            client._on_tape = lambda x: None if rnd.random() < tape else on_tape(x)
            client._on_telemetry = lambda x: None if rnd.random() < telem else on_telemetry(x)
            t0, rows, last, kept, add = clock.now(), [], -1.0, [], s.log.add

            def said(what, *a, **row):
                kept.append((round(clock.now() - t0, 2), what, row))
                return add(what, *a, **row)

            s.log.add = said

            def look() -> bool:
                nonlocal last
                now = clock.now()
                if now - last >= 0.1:
                    last = now
                    ball = s.emulator.world["ball"]
                    est = mode.est.state()
                    err = float(np.hypot(*(np.asarray(est["pos"]) - np.asarray(ball["pos"][:2])))) if est["ok"] else math.nan
                    rows.append((round(now - t0, 2), round(math.hypot(*ball["pos"][:2]), 1), round(err, 2), getattr(host, "unposed", 0) - u0, len(host.ticks), type(host.mode).__name__, s.status().state))
                return bool(b.trials) or now - t0 > 14.0

            await until(look, 300)
            trial = b.trials[0] if b.trials else None
            client._on_tape, client._on_telemetry = on_tape, on_telemetry
            return rows, trial, isinstance(host.mode, Hold), s.runner.trips, kept

    try:
        rows, trial, holds, trips, log = run(go(), 500)
    except Exception as e:
        print("ENDED WITH", case, type(e).__name__, str(e)[:600])
        raise
    print("==", case, "| t, ball mm out, estimate off mm, unposed, ticks, mode, state")
    for r in rows[:: max(1, len(rows) // 25)]:
        print("  ", *r)
    off = np.array([r[2] for r in rows])
    print("== RESULT", case, "| estimate off mm p50 %.2f p95 %.2f max %.2f," % tuple(np.nanpercentile(off, [50, 95, 100])), f"none {np.isnan(off).mean():.0%}, ball out max {max(r[1] for r in rows)}, unposed {rows[-1][3]}, holds {holds}, trips {trips}")
    for r in log:
        if r[1] not in ("pose_bias",):
            print("  LOG", str(r)[:220])
    print("== TRIAL", case, {k: v for k, v in (trial or {}).items() if k not in ("test",)})
