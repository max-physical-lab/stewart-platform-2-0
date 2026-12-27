"""evals/legs.py: what the camera's still says of the legs, and what evals/balltests.py makes of it on the real machine: the look before and after each run,
a loose leg's run void and the round over, a small drift kept and nothing more. The hub is made up, but for the one test that asks the hub's own camera
code for its stills."""

from __future__ import annotations

import json
import subprocess
import time
from contextlib import nullcontext
from types import SimpleNamespace
from typing import Any

import aiohttp
import pytest

from evals import balltests as bt
from evals import legs, spare
from host.base.refused import Refused
from host.camera import visioncal
from space.scene import home_pose
from tests.livestub import host_stub, live_stub, session_stub
from tests.test_visioncal import STILL, FakeStream, Judge

SOUND = [0.05, -0.04, 0.4, -0.01, 0.0, 0.1]
CREPT = [0.05, -0.04, 1.3, -0.01, 0.0, 0.1]  # (less than SLID_DEG from SOUND)
LOOSE = [0.05, -0.04, -12.6, -0.01, 0.6, 0.1]


def row(off: list[float] | None, at: float = 2.0, **more: Any) -> dict[str, Any]:
    """A judged still's row, near home and fitted; `off` None: no still was had."""
    if off is None:
        return {"at": at, "ok": False, "why": "too few corners", "e_deg": None, "rms_px": None, "plate": None}
    good = {"at": at, "ok": True, "why": None, "e_deg": off, "rms_px": 0.8, "plate": [*map(float, home_pose())]}
    return good | more


def seen(off: list[float] | None, **more: Any) -> legs.Look:
    return legs.read(row(off, **more))


def blind(why: str) -> legs.Look:
    return {"judged": False, "why": why, "off_deg": None, "plate": None}


def away(*by: float) -> list[float]:
    """Home, `by` mm and deg off."""
    return [*map(float, home_pose() + by)]


class Hub:
    """The real hub: `stills` are the rows of the stills to come, `trials` the verdicts, both in order. `asked`: what it was asked for, in order."""

    def __init__(self, stills: list[dict[str, Any]], trials: list[str] | None = None):
        self.stills, self.trials = iter(stills), iter(trials or [])
        self.asked: list[str] = []
        self.last, self.slow = row(SOUND, at=1.0), 0

    def ask(self, msg: dict[str, Any]) -> dict[str, Any]:
        """As host/client/api.py Client.ask."""
        self.asked.append(msg["action"])
        if msg["action"] == "vision.measure":
            self.last, self.slow = {**next(self.stills), "at": self.last["at"] + 1}, 2
            return {"busy": True, "last": self.last}
        self.slow = max(self.slow - 1, 0)
        return {"busy": self.slow > 0, "last": self.last}

    def run(self, words: list[str], **_: Any) -> SimpleNamespace:
        """subprocess.run, of `python -m host.client --hub real mode balance …`."""
        assert words[3:7] == ["--hub", "real", "mode", "balance"]
        self.asked.append("trial")
        test, seed = words[words.index("--test") + 1], int(words[words.index("--seed") + 1])
        how = next(self.trials)
        v: dict[str, Any] = {"test": test, "seed": seed, "ok": how == "ok", "void": None}
        if how == "rail":
            v["fail"] = {"why": "rail", "at_s": 7.5, "out_mm": 131.0, "speed_mm_s": 300, "unseen_s": 0.01}
        doc = {"result": {"trial": {"test": v, "checks": []}}}
        return SimpleNamespace(returncode=0 if how == "ok" else 1, stdout=json.dumps(doc))

    def runs(self) -> int:
        return self.asked.count("trial")

    def looks(self) -> int:
        return self.asked.count("vision.measure")


@pytest.fixture
def on(monkeypatch: pytest.MonkeyPatch):
    def put(hub: Hub) -> Hub:
        monkeypatch.setattr(subprocess, "run", hub.run)
        monkeypatch.setattr(bt, "commit", lambda: None)  # it asks git through the same subprocess.run
        monkeypatch.setattr(legs, "Client", lambda url, who: nullcontext(hub))
        monkeypatch.setattr(spare, "short", lambda: None)
        return hub

    return put


def test_a_look_is_the_row_of_the_still_it_asked_for_not_the_one_before(on):
    hub = on(Hub([row(LOOSE)]))
    assert legs.look("real") == {"judged": True, "why": None, "off_deg": LOOSE, "plate": away(0, 0, 0, 0, 0, 0)}
    assert hub.asked == ["vision", "vision.measure", "vision", "vision"], "asked again while it is busy"


def test_a_look_waits_for_the_hubs_own_zero_check_and_says_what_else_refused_it(on, monkeypatch):
    refusals: list[str] = []

    class Busy(Hub):
        def ask(self, msg: dict[str, Any]) -> dict[str, Any]:
            if msg["action"] == "vision.measure" and refusals:
                raise Refused(refusals.pop(0))
            return super().ask(msg)

    monkeypatch.setattr(legs, "POLL_S", 0.0)
    hub, busy = on(Busy([row(SOUND)] * 2)), "vision: busy (zerocheck): wait for it"
    refusals[:] = [busy] * 3
    assert legs.look("real")["off_deg"] == SOUND
    refusals[:] = [none := "cal.vision: this machine has no vision calibration (no camera)"]
    assert legs.look("real") == blind(none)
    monkeypatch.setattr(legs, "WAIT_S", 0.0)
    assert legs.look("real") == blind("no still within 0 s") and hub.looks() == 2
    refusals[:] = [busy] * 2
    assert legs.look("real") == blind(busy) and len(refusals) == 1


@pytest.mark.parametrize(
    ("gone", "why"),
    [
        (ConnectionError("the connection closed while waiting for an answer"), "the connection closed while waiting"),
        (TimeoutError(), "TimeoutError"),
        (aiohttp.ServerDisconnectedError(), "Server disconnected"),
    ],
)
def test_a_hub_that_is_not_there_or_lost_the_still_is_no_look_and_no_end_of_the_round(on, monkeypatch, gone, why):
    class Lost(Hub):
        def ask(self, msg: dict[str, Any]) -> dict[str, Any]:
            return {"busy": False, "last": self.last}

    on(Lost([]))
    assert legs.look("real") == blind("the hub kept no row of the still")

    def refuse(url: str, who: str) -> None:
        raise gone

    monkeypatch.setattr(legs, "Client", refuse)
    look = legs.look("real")
    assert look == blind(look["why"]) and why in str(look["why"])


def test_a_still_is_asked_of_the_hubs_camera_in_its_own_words(tmp_path, monkeypatch):
    """The messages answered by host/camera/visioncal.py, as over a socket, also while the hub has the camera for itself."""

    class AtHome(Judge):
        def call(self, name: str, still: dict[str, Any], geom: Any = None) -> SimpleNamespace:
            got = super().call(name, still, geom).result()
            return SimpleNamespace(result=lambda: {**got, "plate": away(0, 0, 0, 0, 0, 0)})

    monkeypatch.setattr(visioncal, "acquire", lambda live, **kw: time.sleep(0.05) or STILL)
    monkeypatch.setattr(visioncal, "VisionStream", FakeStream)
    store = tmp_path / "calibration.json"
    store.write_text(json.dumps({"version": 1, "rev": 1, "board": {"model": {"cam": [0] * 6}}}))
    served = live_stub(session=session_stub(host=host_stub(), applied=SimpleNamespace(geom=None)))
    off = (0.1, -0.2, -12.6123, 0.3, 0.0, -0.1)
    vc = visioncal.VisionCal(served, {}, store_path=str(store), log_dir=tmp_path, worker=AtHome(off))
    live = live_stub(vision=vc)

    def ask(msg: dict[str, Any]) -> dict[str, Any]:
        try:
            return json.loads(json.dumps(visioncal.verb(live, msg)))
        except ValueError as e:  # (what a client reads of a refusal: host/client/api.py command)
            raise Refused(str(e)) from None

    vc.start()
    try:
        first = legs.read(legs.still(ask))
        vc.measure()
        assert first == legs.read(legs.still(ask))
    finally:
        vc.stop()
    assert first["judged"] and first["off_deg"] == [round(x, 2) for x in off] and len(vc.rows) == 3


def test_a_still_that_does_not_fit_or_is_of_a_plate_away_from_home_is_kept_as_not_judged_and_accuses_no_leg():
    """Parked, a sound leg reads up to 14.5 deg off (docs/pitfalls.md#camera-off-home)."""
    for look, why in (
        (seen(LOOSE, rms_px=3.1), "does not fit the plate (3.1 px, at most 2)"),
        (seen(LOOSE, plate=away(0, 0, 35, 0, 0, 0)), "away from home"),
        (seen(None), "too few corners"),
    ):
        assert not look["judged"] and why in str(look["why"])
        assert legs.loose(look) is None and legs.loose(look, [seen(SOUND), look]) is None
    assert seen(LOOSE, rms_px=3.1)["off_deg"] == LOOSE


def test_a_leg_is_loose_from_5_deg_on_either_way_and_is_named_with_its_motor():
    assert legs.loose(seen(SOUND)) is None and legs.loose(seen([4.9] * 6)) is None
    said = str(legs.loose(seen(LOOSE)))
    assert said.startswith("leg index 2 (motor ID 3) stands 12.6° off its motor. ")
    assert "leg index 4" not in said and "cal recalibrate" in said
    assert "leg index 5 (motor ID 6)" in str(legs.loose(seen([0.0, 5.0, 0.0, 0.0, 0.0, 7.0])))


def test_a_leg_that_slid_over_1_deg_since_the_round_began_is_loose_however_little_it_stands_off():
    """From the first look that could tell, not from the one before: each step may be small. Of 1972 pairs of stills of REAL's sound legs, taken in one
    round (12-14 to 12-25) with the plate in the same place, none read more than 0.57 deg apart."""
    before = [seen(None), seen(SOUND), seen(CREPT)]
    assert legs.loose(before[-1], before) is None, "0.9 deg"
    now = seen([0.05, -0.04, 1.5, -0.01, -1.2, 0.1])
    assert str(legs.loose(now, before)).startswith(
        "leg index 2 (motor ID 3) slid 1.1° in this round and stands 1.5° off its motor; "
        "leg index 4 (motor ID 5) slid 1.2° in this round and stands 1.2° off its motor. "
    )
    assert legs.loose(now, before[2:]) is not None and legs.loose(now) is None
    assert legs.loose(seen([3.0] * 6), [seen([2.1] * 6)]) is None, "an old offset is no slide"
    assert legs.loose(seen(SOUND), [seen(LOOSE, rms_px=3.1), seen(SOUND)]) is None, "that still did not fit"


def test_two_stills_of_a_plate_in_two_places_do_not_say_a_leg_slid():
    """The camera's error is of the place: with the plate in two places near home, sound legs read up to 3.1 deg apart, and 1 pair in 15 over 1 deg."""
    there, now = seen(SOUND, plate=away(0, 0, 9, 0, 0, 0)), seen([0.05, -0.04, 1.5, -0.01, 0.0, 0.1])
    assert there["judged"] and legs.loose(now, [there]) is None
    assert legs.loose(now, [there, seen(SOUND, plate=away(0, 0, 7, 0, 2.9, 0))]) is not None, "the first in its place"
    assert "slid" not in str(legs.loose(seen(LOOSE), [there])), "what was not seen is not made up"


def test_a_run_on_a_leg_that_came_loose_is_void_whatever_it_was_and_the_round_is_over(on, tmp_path, capsys):
    hub = on(Hub([row(SOUND), row(CREPT), row(LOOSE)], ["ok", "rail"]))
    with pytest.raises(SystemExit) as end:
        bt.main(["G", "H", "--hub", "real", "--runs", "3", "--record", "r", "-o", str(tmp_path)])
    out = capsys.readouterr().out
    assert end.value.code == 1 and hub.runs() == 2 and hub.looks() == 3
    assert "G1  1/1 passed, 1 void; legs at most 12.6° off (index 2)" in out
    assert out.splitlines()[-1].startswith(
        "G: G1: leg index 2 (motor ID 3) slid 13.0° in this round and stands 12.6° off its motor."
    )
    (ladder,) = json.loads((tmp_path / "balltests.json").read_text())["ladders"]
    assert ladder["stop"] and ladder["failure"] is None and ladder["passed"] == 0
    first, second = ladder["levels"][0]["verdicts"]
    assert first["ok"] and first["legs"] == {"before": seen(SOUND), "after": seen(CREPT)}, "less is a record"
    assert not second["ok"] and second["void"] == second["stop"] and second["legs"]["after"]["off_deg"] == LOOSE
    assert second["run"] == "r-G1-1" and second["otherwise"].startswith("G1 seed 1: at the rail at 7.5 s")


def test_the_round_of_12_25_ends_at_its_eighth_run_and_not_at_its_fourteenth(on, capsys):
    """How far leg index 2 had slid after each run (deg, from the plate's IMU in the recordings): each run a little, and nothing stopped it till the last."""
    slid = (0, 0.12, 0.05, 0.23, 0.57, 0.67, 0.77, 1.06, 1.59, 2.57, 3.21, 4.17, 4.52, 7.06)
    stills = [row([0.0, 0.0, x, 0.0, 0.0, 0.0]) for x in (0, *slid)]
    hub = on(Hub(stills, ["ok"] * len(slid)))
    with pytest.raises(SystemExit) as end:
        bt.main(["G1", "G2", "H1", "--seeds", "0-4", "--hub", "real"])
    last = json.loads(capsys.readouterr().out.splitlines()[-1])
    assert end.value.code == 1 and hub.runs() == 8 and (last["test"], last["seed"]) == ("G2", 2)
    assert "slid 1.1° in this round" in last["stop"]


def test_a_leg_already_loose_before_the_first_run_lets_none_be_made(on, tmp_path, capsys):
    hub = on(Hub([row(LOOSE)]))
    with pytest.raises(SystemExit) as end:
        bt.main(["F", "--hub", "real", "-o", str(tmp_path)])
    assert end.value.code == 1 and hub.runs() == 0
    assert "F1  0/0 passed, 1 void; legs at most 12.6° off (index 2)" in capsys.readouterr().out


def test_a_look_that_tells_nothing_ends_no_round_and_is_said_and_made_again_before_the_next_run(on, tmp_path, capsys):
    """The first look of a round is often of a parked plate, and a hand or the ball may be in the way of any."""
    hub = on(Hub([row(None), row(SOUND), row(None), row(SOUND), row(SOUND)], ["ok"] * 3))
    bt.main(["G", "--to", "1", "--runs", "3", "--hub", "real", "-o", str(tmp_path)])
    out = capsys.readouterr().out
    assert (
        "3/3 passed, 0 void; legs at most 0.4° off (index 2), legs not judged in 1 of 3 looks (too few corners)" in out
    )
    assert hub.runs() == 3 and hub.looks() == 5


def test_chosen_runs_on_the_real_machine_are_looked_after_too_and_do_not_end_at_a_failure(on, capsys):
    """An earlier round's seeds again, to compare with (12-25 they were given to host.client by hand, and nothing looked at the legs)."""
    hub = on(Hub([row(SOUND), row(SOUND), row(CREPT), row(LOOSE)], ["rail", "ok", "ok"]))
    with pytest.raises(SystemExit) as end:
        bt.main(["G1", "H2", "--seeds", "4-5", "--hub", "real", "--record", "r"])
    lines = [json.loads(x) for x in capsys.readouterr().out.splitlines()]
    assert end.value.code == 1 and hub.runs() == 3
    assert [(v["run"], v["ok"], v["void"] is None) for v in lines] == [
        ("r-G1-4", False, True),
        ("r-G1-5", True, True),
        ("r-H2-4", False, False),
    ]
    assert lines[2]["otherwise"] == "H2 seed 4: passed"


def test_a_run_waits_while_the_mac_is_busy_and_is_made_as_soon_as_it_is_not(on, monkeypatch, capsys):
    hub = on(Hub([row(SOUND)] * 3, ["ok", "ok"]))
    found = iter(["0.2 cores are idle", "it is hot", None, None])

    def short() -> str | None:
        hub.asked.append("short")
        return next(found)

    monkeypatch.setattr(spare, "short", short)
    with pytest.raises(SystemExit) as end:
        bt.main(["G1", "--seeds", "0-1", "--hub", "real"])
    out = capsys.readouterr()
    assert not end.value.code
    assert [x for x in hub.asked if x in ("short", "trial")] == ["short"] * 3 + ["trial", "short", "trial"]
    assert len(out.out.splitlines()) == 2, "stdout is the verdicts, a line each"
    assert "waiting: this Mac is busy: 0.2 cores are idle" in out.err and out.err.count("going on after") == 1


@pytest.mark.parametrize(
    ("busy_pct", "heat", "says"),
    [
        (40, 0, None),
        (40, 1, None),
        (40, None, None),
        (99, 0, "0.1 cores are idle"),
        (85, 0, "1.2 cores are"),
        (40, 2, "it is hot"),
    ],
)
def test_a_mac_can_carry_a_run_with_cores_free_and_cool_whatever_its_load_average(monkeypatch, busy_pct, heat, says):
    monkeypatch.setattr(spare.os, "cpu_count", lambda: 8)
    monkeypatch.setattr(spare.os, "getloadavg", lambda: (300.0, 300.0, 300.0))
    monkeypatch.setattr(spare.psutil, "cpu_percent", lambda over: busy_pct)
    monkeypatch.setattr(spare.cpuuse, "thermal", lambda: lambda: heat)
    got = spare.short()
    assert got is None if says is None else got is not None and got.startswith(says)


def test_a_simulated_hubs_legs_are_not_looked_at(monkeypatch, capsys):
    """Its camera, where it has one, is the bench's: the row would be of another machine."""
    asked: list[list[str]] = []

    def cli(words: list[str], **_: Any) -> SimpleNamespace:
        asked.append(words[5:])
        doc = {"result": {"trial": {"test": {"test": "G1", "seed": 0, "ok": True, "void": None}, "checks": []}}}
        return SimpleNamespace(returncode=0, stdout=json.dumps(doc))

    monkeypatch.setattr(subprocess, "run", cli)
    with pytest.raises(SystemExit) as end:
        bt.main(["G1", "--seeds", "0", "--hub", "sim"])
    assert end.value.code == 0 and [x[0] for x in asked] == ["sim", "mode"]
    assert "legs" not in json.loads(capsys.readouterr().out)
