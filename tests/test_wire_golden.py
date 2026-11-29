"""The wire migration moved keys and nothing else (hw-console phase 3): a seeded session's hello and 300 frames
(tests/wirescenario.py), mapped back through the declared table below, hash to what the code before the migration sent
(recorded on origin/main 8d0e761d, per platform: tests/goldens/<platform>/). A key that moved wrongly, a value that changed or a
key added without a row here changes the hash. Content only: `w` (the host's wall clock) and hello.build (a git rev) vary per run."""

from __future__ import annotations

import hashlib
import json

from host import robotjson
from tests import wirescenario

# frame: the new path -> the old one (the data are moved, not copied)
FRAME_MOVED = {"t": "sim.t", "q": "sim.joints", "base.pose": "sim.world", "k": "sim.k", "rt": "sim.rt", "paused": "sim.paused"}
FRAME_ADDED = ["mode", "driver", "lease", "power_can", "machine", "shadow"]  # mode: hwc/1 requires it at the top level (host.mode stays); P1.3, P1.5, P1.13, P2.4c (agentArm: gone 11-30)
FRAME_VOLATILE = ["w"]
# hello: kept as they were except `rate`, a number then, {frame_hz, ctrl_hz} now (hwc/1); the rest are additions
HELLO_MOVED = {"rate.ctrl_hz": "rate"}
HELLO_ADDED = ["proto", "robot", "robot_hash", "joints", "q_home", "scene", "modes", "k", "paused", "leaseRenewS", "readiness",
               "kind", "machine", "machineInfo", "verbs", "powerWords", "powerForceable"]  # P1.3-P1.5 (04 §7.6); powerForceable: the release guard
HELLO_VOLATILE = ["build"]


def _take(d: dict, path: str):
    *head, last = path.split(".")
    for k in head:
        d = d[k]
    return d.pop(last)


def _put(d: dict, path: str, value) -> None:
    *head, last = path.split(".")
    for k in head:
        d = d.setdefault(k, {})
    d[last] = value


def old_frame(f: dict, legs: int) -> dict:
    """A new frame in the layout of the one before: every moved value back at its old path (q per leg: 6 x 6)."""
    f = json.loads(json.dumps(f))
    for new, old in FRAME_MOVED.items():
        v = _take(f, new)
        _put(f, old, [v[i:i + len(v) // legs] for i in range(0, len(v), len(v) // legs)] if new == "q" else v)
    for k in [*FRAME_ADDED, *FRAME_VOLATILE]:
        f.pop(k)
    f.pop("base")  # emptied by base.pose
    return f


def old_hello(h: dict) -> dict:
    h = json.loads(json.dumps(h))
    for new, old in HELLO_MOVED.items():
        _put(h, old, _take(h, new))
    for k in [*HELLO_ADDED, *HELLO_VOLATILE]:
        h.pop(k)
    return h


def digest(x) -> str:
    return hashlib.sha256(json.dumps(x, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def test_the_wire_moved_keys_and_nothing_else(rig_json, golden):
    hello, frames = wirescenario.run(rig_json)
    legs = len(rig_json["legs"])
    golden("frames300", digest([old_frame(f, legs) for f in frames]))
    golden("hello", digest(old_hello(hello)))


P50_BEFORE = 1900  # bytes: the median compact-JSON frame (without `w`) of this scenario on origin/main 8d0e761d (docs: 1.49-2.66 kB)
P50_ADDED_MAX = 185  # bytes the P1 keys (driver, lease, power_can) may add to the median frame (04 P1.5, D2; 181 measured 11-30: power_can 108 B)
LATER = ("driver", "lease", "power_can")


def _p50(frames, drop=()) -> float:
    sizes = sorted(len(json.dumps({k: v for k, v in f.items() if k != "w" and k not in drop}, separators=(",", ":"))) for f in frames)
    return (sizes[len(sizes) // 2 - 1] + sizes[len(sizes) // 2]) / 2


def test_the_median_frame_is_within_one_percent_of_what_it_was(rig_json):
    """The data moved, they were not duplicated: the frame is +5 bytes (1905) (the `base` wrapper and top-level `mode`, less shorter keys),
    without the keys P1 added; those add at most P50_ADDED_MAX to the median."""
    _, frames = wirescenario.run(rig_json)
    p50 = _p50(frames, LATER)
    assert abs(p50 - P50_BEFORE) <= 0.01 * P50_BEFORE, f"median frame {p50} B, was {P50_BEFORE} B"
    assert _p50(frames) - p50 <= P50_ADDED_MAX, f"the P1 keys add {_p50(frames) - p50} B to the median frame"


def test_every_frame_row_is_used_and_the_robot_is_the_rigs(rig_json):
    """The table is the whole difference: no moved key is left in `sim`, and hello's joints are the rig's 36."""
    hello, frames = wirescenario.run(rig_json)
    assert not {"t", "joints", "world", "k", "rt", "paused"} & set(frames[0]["sim"])
    assert set(frames[0]) == {"type", "t", "w", "q", "base", "mode", "paused", "k", "rt", "driver", "lease", "power_can", "machine", "shadow", "host", "sim"}
    assert hello["joints"] == [j["name"] for j in robotjson.robot_of(rig_json)["joints"]] and len(hello["joints"]) == 36
