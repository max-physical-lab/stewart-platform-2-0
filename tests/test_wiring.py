"""The wiring check (host/calrun/wiring.py, `cal wiring`) on the simulated machine (CMachine): a healthy wiring passes, and each wiring fault
fails with the line that names its bus and drive ID. The emulator's run through the real link is tests/test_wiring_emu.py. No motion is
commanded, and nothing is written: the calibration file is the same bytes after the check."""

import json
from dataclasses import replace

import numpy as np
import pytest

from host.calrun import wiring as W
from host.emu.cmachine import CMachine
from hwc.motor.fwcfg import drive_can_buses
from host.base.machines import BOARD
from hwc.motor.linkvocab import AUX_NEVER


def _run(m, **kw):
    def wait(dt):
        t = m.plant.t + dt
        while m.plant.t < t:
            m.step()

    return W.check(m, m.calib, wait, **kw)


def _failing(lines):
    return [x for x in lines if not x["ok"]]


@pytest.fixture(scope="module")
def healthy():
    m = CMachine(None, booted=True)
    m.boot()
    return _run(m)


def test_the_bus_names_come_from_board_h():
    assert drive_can_buses(BOARD) == (
        ("FDCAN2", "PB5", "PB6"),
        ("FDCAN1", "PD0", "PD1"),
    )  # firmware/g474/machines/stewart/board.h, bus 0 first


def test_a_healthy_wiring_passes_and_says_what_it_could_not_see(healthy):
    assert W.passed(healthy), _failing(healthy)
    assert any(
        x["warn"] and x["name"] == W.REST_NAME for x in healthy
    )  # the swap the check cannot see is said, not passed silently
    assert sum(x["name"].startswith("ID ") for x in healthy) == 6


def test_a_silent_drive_fails_its_line_with_its_id_leg_and_bus():
    m = CMachine(None, booted=True)
    m.boot()
    m.world.fault(4, "mute")  # leg 4 = drive ID 5, on FDCAN1 (IDs 4-6)
    bad = _failing(_run(m))
    names = {x["name"]: x for x in bad}
    assert "ID 5 (leg 4)" in names, [x["name"] for x in bad]
    assert "silent" in names["ID 5 (leg 4)"]["value"] and "FDCAN1" in names["ID 5 (leg 4)"]["wire"]
    assert not any(x["name"].startswith("ID 1 ") for x in bad)  # the other drives are not blamed


def test_a_whole_silent_bus_is_one_line_about_its_cable_and_its_error_counter_says_no_ack():
    m = CMachine(None, booted=True)
    m.boot()
    for leg in (3, 4, 5):
        m.world.fault(leg, "mute")
    m.app.set_ec(1, 128, 0)  # the bus's TEC at the no-ACK value (the G474's ECR)
    bad = _failing(_run(m))
    bus = next(x for x in bad if x["name"].startswith("FDCAN1 (") and x["name"].endswith("drives"))
    assert "all 3 drives silent" in bus["wire"] and "cable" in bus["wire"]
    assert not any(
        x["name"].startswith("ID 4 (") or x["name"].startswith("ID 6 (") for x in bad
    )  # one line for the bus, not three
    err = next(x for x in bad if x["name"].startswith("FDCAN1 (") and x["name"].endswith("errors"))
    assert err["value"] == "TEC 128 REC 0" and "no ACK" in err["wire"]


def test_error_counters_alone_fail_their_bus_line():
    m = CMachine(None, booted=True)
    m.boot()
    m.app.set_ec(0, 0, 96)  # bus 0 (FDCAN2): REC rising, the bad-frame case
    bad = _failing(_run(m))
    err = next(x for x in bad if x["name"].startswith("FDCAN2 (") and x["name"].endswith("errors"))
    assert err["value"] == "TEC 0 REC 96" and "bad frames" in err["wire"]


def test_two_swapped_addresses_are_seen_as_motion_not_as_a_silent_drive():
    """Drive IDs 4 and 5 exchanged on their legs while the CONFIG says identity: the wrong drive follows each leg's target, the platform
    moves at rest, and no drive is silent (each answers with its own ID). The motion tier (legmap) is the test for which leg is which."""
    m = CMachine(None, booted=True, addr=[1, 2, 3, 5, 4, 6])
    m.boot()
    bad = _failing(_run(m))
    assert any(x["name"] == "encoders still" for x in bad)
    assert not any("silent" in x["value"] for x in bad)


def test_the_check_writes_nothing(tmp_path):
    path = tmp_path / "calibration.json"
    doc = {
        "version": 1,
        "legmap": [1, 2, 3, 4, 5, 6],
        "sign": [1, -1, 1, -1, 1, -1],
        "turns": [0] * 6,
        "zero": [0.0] * 6,
        "rev": 7,
    }
    path.write_text(json.dumps(doc))
    before = path.read_bytes()
    m = CMachine(None, booted=True)
    m.boot()
    _run(m)
    assert path.read_bytes() == before


def _cold(addr=None):
    """A cold machine at rest, configured, its drives off: the pose the host's last rest file would record. hold=0: free fall onto the stops
    (the real gearbox holds where it was released: #297, so a real rest is wherever it was last left; the check only compares it with itself)."""
    from plant.plant import Plant  # lazy: defers the MuJoCo model

    p = Plant(None, powered=False, hold=0.0)
    p.advance(1.5)
    m = CMachine(plant=p, booted=False, addr=addr)
    m.configure()
    return m


def _last(ref):
    """The host's last pose as `ref` stood at it (host/safety/lastpose.py's file, read back)."""
    from host.safety import continuity as c

    frame = c.Frame(sign=list(ref.calib.sign), turns=list(ref.calib.turns), cal_rev=ref.calib.rev)
    return c.LastPose(tuple(float(x) for x in ref.status().q), frame, 1, 0.0, True)


def _check_cold(m, rest):
    def wait(dt):
        t = m.plant.t + dt
        while m.plant.t < t:
            m.step()

    return W.check(m, m.calib, wait, rest=rest)


def test_a_cold_machine_at_its_last_rest_passes_every_leg():
    ref = _cold()
    lines = _check_cold(ref, _last(ref))
    assert W.passed(lines), [(x["name"], x["value"]) for x in lines if not x["ok"]]
    assert W.complete(lines)
    assert sum(x["name"].endswith(W.REST_SUFFIX) for x in lines) == 6


def test_two_swapped_drives_fail_their_last_rest_lines_by_id():
    """IDs 4 and 5 exchanged on legs 3 and 4 against the identity machine's last rest: those two legs fail, named by ID."""
    ref = _cold()
    last = _last(ref)
    swapped = _cold(addr=[1, 2, 3, 5, 4, 6])
    bad = {x["name"] for x in _check_cold(swapped, last) if not x["ok"]}
    assert {f"ID 4 (leg 3){W.REST_SUFFIX}", f"ID 5 (leg 4){W.REST_SUFFIX}"} <= bad, sorted(bad)
    assert f"ID 1 (leg 0){W.REST_SUFFIX}" not in bad


def test_a_last_pose_that_cannot_be_judged_is_a_warning_with_its_reason_not_a_swap():
    """A pose written while holding (power cut: the plate sags after it), none at all, or another frame: the check says it did not judge (#693)."""
    swapped = _cold(addr=[1, 2, 3, 5, 4, 6])  # (what would read as a swap against a good reference)
    for word in (
        "not written from a settled rest",
        "no readable last pose file",
    ):  # (W.rest_reference's reasons, tested below)
        rest = word
        lines = _check_cold(swapped, rest)
        line = next(x for x in lines if x["name"] == W.REST_NAME)
        assert line["ok"] and line["warn"] and not line["checked"] and word in line["value"], line
        assert W.passed(lines) and not W.complete(lines)
        assert not any(x["name"].endswith(W.REST_SUFFIX) for x in lines)  # (no per-leg line: nothing was compared)


def test_rest_reference_reads_the_file_and_says_why_it_cannot(tmp_path):
    from types import SimpleNamespace

    from host.safety import continuity as c

    def _why(path, calib) -> str:
        why = W.rest_reference(path, calib)
        assert isinstance(why, str), why
        return why

    calib = SimpleNamespace(sign=[1] * 6, turns=[0] * 6, rev=3)
    path = str(tmp_path / "last_pose.json")
    assert "no readable" in _why(path, calib)
    frame = c.Frame(sign=[1] * 6, turns=[0] * 6, cal_rev=3)
    c.write_last_pose(path, [0.1] * 6, frame, 1, 0.0)
    assert "settled rest" in _why(path, calib)  # (a periodic write, or a file from before the mark)
    c.write_last_pose(path, [0.1] * 6, frame, 2, 0.0, rest=True)
    ref = W.rest_reference(path, calib)
    assert not isinstance(ref, str) and ref.rest
    other = SimpleNamespace(sign=[1] * 6, turns=[1] * 6, rev=3)
    assert "other signs or turns" in _why(path, other)


def test_a_leg_a_whole_turn_or_a_residue_off_its_last_rest_fails_and_a_hair_passes():
    """The continuity check's own comparison (host/safety/continuity.py classify): a whole-turn relabel and a few degrees both fail; creep passes."""
    from types import SimpleNamespace

    import numpy as np

    ref = _cold()
    q0 = np.asarray(ref.status().q)
    turned, residue, hair = q0.copy(), q0.copy(), q0.copy()
    turned[2] += W.TURN
    residue[4] += np.radians(5.0)
    hair[1] += np.radians(0.3)
    lines = W.rest_lines(_last(ref), SimpleNamespace(state="off"), W.buses(), [1, 2, 3, 4, 5, 6], np.array([turned]))
    assert {x["name"] for x in lines if not x["ok"]} == {f"ID 3 (leg 2){W.REST_SUFFIX}"}
    lines = W.rest_lines(_last(ref), SimpleNamespace(state="off"), W.buses(), [1, 2, 3, 4, 5, 6], np.array([residue]))
    assert {x["name"] for x in lines if not x["ok"]} == {f"ID 5 (leg 4){W.REST_SUFFIX}"}
    lines = W.rest_lines(_last(ref), SimpleNamespace(state="off"), W.buses(), [1, 2, 3, 4, 5, 6], np.array([hair]))
    assert all(x["ok"] for x in lines)


def test_the_esp_link_line_warns_when_absent_or_silent_and_passes_with_its_rate_when_fresh():
    from host.calrun.wiring import esp_line
    from hwc.motor import wire

    def h(aux):
        return wire.HealthMsg(
            0, 0, 0, 0, 0, 0, (0, 0), (0, 0), (0,) * 6, (0,) * 6, (0,) * 6, (0,) * 6, (0,) * 6, 0, 0, (0,) * 6, 0, aux
        )

    assert esp_line([])["warn"] and esp_line([(0.0, h(None))])["value"].startswith("this firmware has no ESP link")
    never = esp_line([(0.0, h((0, 0, 0, 0, 0, 0, AUX_NEVER)))])
    assert never["ok"] and never["warn"] and "GPIO10" in never["wire"]
    assert esp_line([(0.0, h((9, 9, 0, 0, 0, 9, 5000)))])["value"].startswith("silent 5.0 s")
    fresh = esp_line([(0.0, h((100, 10, 0, 0, 0, 10, 5))), (1.0, h((1100, 60, 1, 1, 2, 62, 8)))])
    assert (
        fresh["ok"]
        and not fresh["warn"]
        and fresh["value"].startswith("good 60 (50/s), bad 1, uart errors 1, missed 2, last seq 62")
    )


class _OnePathBroken:
    """A healthy simulated machine with one of the three ways the check hears a drive broken for leg 4 (drive ID 5), the other two intact
    (#1327): `read time` its read time stops (its q still valid, its requests answered), `qok` the G474 calls its q invalid (its reads still
    advancing), `misses` its requests go unanswered (reads and qok fine)."""

    LEG = 4

    def __init__(self, path: str):
        self.m = CMachine(None, booted=True)
        self.m.boot()
        self.path, self._frozen, self._frames = path, None, {}

    def __getattr__(self, name):
        return getattr(self.m, name)

    def status(self):
        st = self.m.status()
        if self.path != "read time":
            return st
        t = np.array(st.t, float)
        self._frozen = t[self.LEG] if self._frozen is None else self._frozen
        t[self.LEG] = self._frozen
        return replace(st, t=t)

    @property
    def msg(self):
        msg = self.m.msg
        st = self.status()
        return replace(msg, status=st, qok=msg.qok & ~(1 << self.LEG) if self.path == "qok" else msg.qok)

    def health(self):
        if self.path != "misses":
            return self.m.health()
        out = []
        for (
            t,
            h,
        ) in (
            self.m.health()
        ):  # (the same object for the same frame: the check finds the window's new frames by identity)
            if id(h) not in self._frames:
                misses = list(h.misses)
                misses[self.LEG] += h.seq
                self._frames[id(h)] = (h, replace(h, misses=tuple(misses)))
            out.append((t, self._frames[id(h)][1]))
        return out


@pytest.mark.parametrize(
    ("path", "says"),
    [("read time", "silent: no encoder read"), ("qok", "its q is not valid"), ("misses", "unanswered: misses")],
)
def test_each_way_the_check_hears_a_drive_fails_its_line_alone(path, says):
    """#1327: the check hears a drive three ways (its read time advancing, its qok, its HEALTH counts), and each alone fails the drive's
    line, saying which: on sp2-daemon the read time once copied qok, so one of the three was the other twice."""
    m = _OnePathBroken(path)
    lines = _run(m)
    bad = {x["name"]: x["value"] for x in _failing(lines)}
    assert set(bad) == {"ID 5 (leg 4)"}, bad
    assert says in bad["ID 5 (leg 4)"] and bad["ID 5 (leg 4)"].count(";") == 0, bad
