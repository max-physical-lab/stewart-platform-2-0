"""The control page's hello rows that its tests read: tests/hello_rows.json is the host's launch table and move limits, pinned."""

import json
from pathlib import Path

from host import hostframe, launch, pitch

ROWS = json.loads((Path(__file__).resolve().parent / "hello_rows.json").read_text())


def test_the_pinned_rows_are_the_hosts_hello_rows():
    assert ROWS == {"launch": pitch.launch_table(), "moveLimits": hostframe.move_limits()}


def test_the_launch_table_has_a_slider_per_mode_and_ordered_envelope_ranges():
    assert set(pitch.LAUNCH_RANGE) == set(launch.LAUNCH_MODES)
    for name, env in pitch.ENVELOPES.items():
        for key in ("height", "distance", "apex"):
            if key in env:
                assert env[key][0] < env[key][1], (name, key)
