"""The control page's hello rows that its tests read: tests/hello_rows.json is the host's launch table, move limits and judge table, pinned."""

import json
import math
from pathlib import Path
from types import SimpleNamespace

from host.session import hostframe
from host.contract import verbs
from host.world import launch, pitch
from hw.drop import judge_table

ROWS = json.loads((Path(__file__).resolve().parent / "hello_rows.json").read_text())


def test_the_pinned_rows_are_the_hosts_hello_rows():
    assert ROWS == {"launch": pitch.launch_table(), "moveLimits": hostframe.move_limits(), "judge": judge_table()}


def test_the_judge_table_is_in_every_machines_hello():
    safety = SimpleNamespace(extent=None, crank=None)
    for rig in (verbs.PLATFORM, verbs.CRANK):
        assert hostframe.machine_hello(1.0, [0.0] * 6, safety, {}, rig)["judge"] == judge_table()


def test_the_page_sliders_sit_inside_the_host_bounds():
    s = pitch.launch_table()
    assert s["height"]["hi"] <= pitch.HEIGHT_MAX and s["distance"]["hi"] <= pitch.REACH
    assert s["spin"]["hi"] * 2 * math.pi <= pitch.SPIN_MAX  # rev/s -> rad/s stays under the host's bound (rounded down)
    assert s["range"]["speed"]["hi"] * 1e3 <= pitch.SPEED_MAX and s["range"]["time"]["hi"] <= pitch.TIME_MAX
    assert s["range"]["elevation"]["hi"] < 90 and s["range"]["apex"]["hi"] == pitch.HEIGHT_MAX
    assert 0 < s["aimFraction"] <= 1


def test_moveLimits_are_sent_to_the_crank_rig_only():
    safety = SimpleNamespace(extent=None, crank=None)
    assert "moveLimits" not in hostframe.machine_hello(1.0, [0.0] * 6, safety, {}, verbs.PLATFORM)
    assert hostframe.machine_hello(1.0, [0.0] * 6, safety, {}, verbs.CRANK)["moveLimits"] == hostframe.move_limits()


def test_the_launch_table_has_a_slider_per_mode_and_ordered_envelope_ranges():
    assert set(pitch.LAUNCH_RANGE) == set(launch.LAUNCH_MODES)
    for name, env in pitch.ENVELOPES.items():
        for key in ("height", "distance", "apex"):
            if key in env:
                assert env[key][0] < env[key][1], (name, key)
