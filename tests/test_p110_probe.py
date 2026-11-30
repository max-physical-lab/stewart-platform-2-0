"""The probes (tools/p110_runner.py --probe units|keep) as exit codes: pure, against the fake hub (tests/p110_fake.py)."""

from __future__ import annotations

import io
import math

from tests.p110_fake import G, R, Hub, env, frame


def test_the_units_probe_exits_zero_on_a_one_degree_move_and_one_on_a_wrong_one(tmp_path):
    ok_hub = Hub(frames=[frame(q=[0.0] * 6), frame(q=[math.radians(1.0), 0, 0, 0, 0, 0])])
    assert R.run_probe(env(ok_hub), "units", out=io.StringIO()) == 0
    assert ["move", "--target", "1.0000", "--legs", "0"] in ok_hub.calls  # leg 0 to its reading + 1° (the move row: absolute theta, deg)
    bad_hub = Hub(frames=[frame(q=[0.0] * 6), frame(q=[math.radians(3.0), 0, 0, 0, 0, 0])])
    buf = io.StringIO()
    assert R.run_probe(env(bad_hub), "units", out=buf) == 1 and "[FAIL]" in buf.getvalue()


def test_the_units_probe_is_not_run_on_felix_and_exits_two(tmp_path):
    assert R.run_probe(env(Hub(), machine="felix"), "units", out=io.StringIO()) == 2


def test_the_keep_probe_writes_once_with_keep_fraction_and_exits_zero_on_a_clean_store_diff(tmp_path):
    q0 = [0.0] * 6
    hub = Hub(cal={"rev": 5, "turns": [0] * 6}, diff={"zero": [[0], [0]]}, frames=[frame(q=q0)])
    buf = io.StringIO()
    assert R.run_probe(env(hub), "keep", out=buf) == 0, buf.getvalue()
    assert len(hub.zero_calls) == 1
    call = hub.zero_calls[0]
    assert call[:2] == ["cal", "zero"] and "--keep-fraction" in call and "--expect-rev" in call and call[call.index("--expect-rev") + 1] == "5"
    assert call[call.index("--legs") + 1] == "all" and call[call.index("--truth-deg") + 1].count(",") == 5  # six θ, written back as read


def test_the_keep_probe_fails_on_a_non_host_key_change(tmp_path):
    hub = Hub(cal={"rev": 5, "turns": [0] * 6}, diff={"meta": [{}, {"x": 1}]}, frames=[frame(q=[0.0] * 6)])
    buf = io.StringIO()
    assert R.run_probe(env(hub), "keep", out=buf) == 1 and "changed non-host keys: ['meta']" in buf.getvalue()


def test_keep_theta_is_the_crank_map_inverse_of_the_readings():
    assert G.keep_theta([0.0] * 6) == "16.000000,16.000000,16.000000,16.000000,16.000000,16.000000"
