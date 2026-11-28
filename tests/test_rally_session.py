"""A rally session (docs/rally.md §4.13): what outlives a serve and a mode entry, and the bench that serves again on one host
(rally/session.py, rally/bench.py --session, rally/pair.py --serves)."""

import json

import numpy as np
import pytest

from host import rallylive
from rally import pair, session
from tests.test_rally_host import cam, rally  # noqa: F401 — fixtures


def test_the_cameras_learners_outlive_the_modes_entry(cam):  # noqa: F811
    from balance.ball import BALLS
    from balance.wall import Wall
    from host.rallier import Rally
    from rally.orbit import Setup

    setup = Setup(Wall(distance=0.3, azimuth=270.0), 0.8)
    kept: dict = {}  # the session's (host/modectx.py rally_cam)
    a = Rally(BALLS["tennis"], cam, setup)
    rallylive.carry(kept, a)
    nz = a.flight.noise
    assert nz is not None and a.bias is not None
    nz.s_px.extend([70 * 0.455 * 4.0] * 60)  # a pixel noise of 2 px learned
    nz.s_d.extend([70 * 0.455 * 9.0] * 60)
    nz._refresh()
    a.flight.tl.reads.append((np.array([0.01, -0.02]), np.diag([1e-6, 1e-6])))
    a.flight.tl.reads.append((np.array([0.0101, -0.0199]), np.diag([1e-6, 1e-6])))
    a.bias.b[:] = (5.0, 6.0)
    b = Rally(BALLS["tennis"], cam, setup)  # the wall's setup changed: a new mode entry
    assert b.flight.noise is not nz and b.bias is not None and not b.flight.noise.ready  # pyright: ignore[reportOptionalMemberAccess]
    rallylive.carry(kept, b)
    assert b.flight.noise is nz and nz.ready
    assert nz.px == pytest.approx(2.0, rel=0.05) and nz.d_px == pytest.approx(3.0, rel=0.05)
    assert b.flight.tl is a.flight.tl and b.flight.tl.faults is b.flight.faults
    np.testing.assert_allclose(b.flight.tilt, b.flight.tl.tilt())
    assert np.abs(b.flight.tilt[:2]).max() > 0.009  # the reads' tilt in use from the first frame
    assert not b.bias.b.any() and b.wd == (0.0, b.spec.wall_prior ** 2)  # the wall's learners are the setup's: anew


def test_reset_stats_zeroes_the_counters_and_keeps_the_rest(rally):  # noqa: F811
    st = rally.stats
    st["plans"], st["failed"] = 7, 3
    st["binding"]["reach"] = 4
    st["tick_s"].extend([1.0, 2.0])
    st["ew"].append(0.9)
    session.reset_stats(rally)
    assert st["plans"] == st["failed"] == 0 and st["binding"] == {} and not st["tick_s"] and not st["ew"]


def test_pair_takes_a_sessions_first_serves_or_the_later_ones(tmp_path):
    rows = [{"seed": s, "serve_n": k, "hits": 6, "end": "cap"} for s in (1, 2) for k in range(3)]
    f = tmp_path / "b.json"
    f.write_text(json.dumps({"rows": rows}))
    assert sorted(pair.load(str(f))) == [(s, k) for s in (1, 2) for k in range(3)]
    assert sorted(pair.load(str(f), "first")) == [(1, 0), (2, 0)]
    assert sorted(pair.load(str(f), "later")) == [(s, k) for s in (1, 2) for k in (1, 2)]
    legacy = tmp_path / "old.json"  # a lone rally's row has no serve_n: serve 0
    legacy.write_text(json.dumps({"rows": [{"seed": 5, "hits": 1, "end": "cap"}]}))
    assert list(pair.load(str(legacy), "first")) == [(5, 0)] and not pair.load(str(legacy), "later")


def test_serve_offsets_are_the_draws_first_then_a_stream_of_their_own():
    assert session.serve_xy(3, 0, (1.5, -2.5)) == (1.5, -2.5)
    a, b = session.serve_xy(3, 1, (0, 0)), session.serve_xy(3, 2, (0, 0))
    assert a != b and a == session.serve_xy(3, 1, (9, 9))


def test_a_session_serves_again_on_one_host():
    """Two serves on one machine (the plant, 1 hit each): a row per serve, the host idle between them, the counters each serve's own."""
    from balance.wall import Wall
    from rally.draw import ball_camera, machine
    from rally.orbit import Setup

    wall = Wall(distance=0.3, azimuth=270.0)
    truth, camera, level, tw, serve = ball_camera(2000, {}, wall)
    tw, world = machine(2000, {}, tw, True)
    rows = session.run(Setup(wall, 0.8), 2, truth=truth, wall=tw, camera=camera, seed=2000, level=level, first=serve, max_hits=1,
                       world=world)
    assert [r["serve_n"] for r in rows] == [0, 1]
    assert all(r["end"] in ("cap", "dead", "wall miss", "off plate", "camera lost", "unplannable", "stalled") for r in rows)
    assert rows[0]["noise"] is not None and rows[1]["noise"] is not None
    assert rows[1]["plans"] < 3 * rows[0]["plans"] + 20  # (the serve's own count, not the session's running total)
