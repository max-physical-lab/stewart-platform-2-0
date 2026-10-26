"""Rally in the live session (host/rallylive.py, host/automodes.py): the mode's lifecycle (entered home first, the wall
in the plant only while it is on, a serve rallied, the tally), its setup through the host's command path (validated,
re-entering the mode), and the tally's ends on the mode alone (no plant)."""

import numpy as np
import pytest

import host.automodes
from balance.wall import Wall
from host import rallylive
from host.live import Live
from host.rallylive import TIMEOUT, Tallied
from tests.session import drive
from tests.test_rally_host import BALL, SETUP, _ball_at, _strike, cam, rally  # noqa: F401 — fixtures

from balance import wall as wall_slots


@pytest.fixture(scope="module")
def live(rig_json):
    with pytest.MonkeyPatch.context() as mp:  # the plans in the worker, applied at once: no wall clock in the session
        mp.setattr(host.automodes, "PLANNER", "proc")
        yield Live(rig_json, [].append, ball="tennis", powered=True, seed=0)


@pytest.fixture(autouse=True)
def idle(live):
    """Every test starts from Hold with no ball and the default setup (the session is the module's)."""
    live.rally_aim = dict(rallylive.AIM)
    live._apply({"type": "mode", "mode": "idle"})
    live._apply({"type": "sim", "action": "remove"})


def wall_on(live) -> float:
    """The plant's wall slot ON (1: a wall) and the face's distance from the plate center (m): the world's."""
    B = live.plant.ball_consts()[0]
    return float(B[wall_slots.ON])


def face_distance(live) -> float:
    B = live.plant.ball_consts()[0]
    c = live.sensor.cam.center[:2] * 1e-3
    return float(c[0] * B[wall_slots.NX] + c[1] * B[wall_slots.NY] - B[wall_slots.D])


def test_the_mode_is_entered_home_first_and_the_wall_is_the_modes(live):
    assert wall_on(live) == 0.0
    live._apply({"type": "mode", "mode": "rally"})
    f = drive(live, 0.0)
    r = f["host"]["ret"]
    assert live.mode == "rally" and r["phase"] == "approaching" and isinstance(live.host.mode, Tallied)
    assert wall_on(live) == 1.0 and face_distance(live) == pytest.approx(0.30)  # D 0.30 m: the defaults
    assert r["rally"]["hits"] == r["rally"]["streak"] == r["rally"]["best"] == 0
    n = np.array(r["rally"]["wall"]["n"])
    np.testing.assert_allclose(n, Wall(azimuth=270.0).out()[:2], atol=1e-9)  # azimuth 270: the normal +y
    assert r["rally"]["wall"]["aim"][2] - r["rally"]["wall"]["top"] == pytest.approx(800.0)  # H 0.8 m over the plate's top
    assert drive(live, 1.5)["host"]["ret"]["phase"] == "waiting"
    live._apply({"type": "mode", "mode": "return"})  # another mode: no wall (a thrown ball is not turned back off it)
    drive(live, 0.0)
    assert live.mode == "return" and wall_on(live) == 0.0
    live._apply({"type": "mode", "mode": "rally"})
    drive(live, 0.0)
    assert wall_on(live) == 1.0
    live._apply({"type": "mode", "mode": "idle"})
    drive(live, 0.0)
    assert live.mode == "idle" and wall_on(live) == 0.0


def test_a_serve_is_rallied_and_the_wall_learned(live):
    live._apply({"type": "mode", "mode": "rally"})
    drive(live, 1.5)
    live._apply({"type": "sim", "action": "drop", "xy": [0, 0], "height": 600, "v": [0, 0]})  # the Rally card's Serve
    for _ in range(40):  # up to 10 s: three strikes connected (one per ~0.77 s)
        y = drive(live, 0.25)["host"]["ret"]["rally"]
        if y["hits"] >= 3:
            break
    assert y["hits"] >= 3 and y["streak"] == y["hits"] and y["best"] == y["streak"] and y["end"] is None, y
    assert y["miss"] is not None and y["miss"] < 50.0  # the contact error the host read of its last strike (CONNECT)
    assert y["learn"]["nOffset"] >= 1 and abs(y["learn"]["offset"]) < 3.0 and 0.6 < y["learn"]["ew"] < 0.9
    assert y["learn"]["faults"] == 0 and y["learn"]["tiltReads"] >= 0  # (a learner that raised is counted in the frame)
    assert y["fallback"] == 0


def test_the_tape_error_is_the_worlds_own_and_the_host_learns_it(live):
    live._apply({"type": "rally", "offset": 6.0})  # not in the mode yet: kept for it
    assert live.rally_aim["offset"] == 6.0 and wall_on(live) == 0.0
    live._apply({"type": "mode", "mode": "rally"})
    drive(live, 0.0)
    assert face_distance(live) == pytest.approx(0.294)  # 6 mm toward the machine: the world's face, not the taped one
    r = drive(live, 0.0)["host"]["ret"]["rally"]
    assert r["wall"]["d"] == pytest.approx(-300.0)  # the host believes the taped one


def test_a_new_setup_in_the_mode_enters_it_again(live):
    live._apply({"type": "mode", "mode": "rally"})
    drive(live, 0.0)
    was = live.host.mode
    live._apply({"type": "rally", "distance": 350.0, "height": 700.0, "azimuth": 180.0})
    drive(live, 0.0)
    assert live.mode == "rally" and live.host.mode is not was and live.host.mode.setup.wall.distance == pytest.approx(0.35)
    assert live.host.mode.setup.height == pytest.approx(0.7) and live.host.mode.setup.wall.azimuth == 180.0
    assert face_distance(live) == pytest.approx(0.35)
    r = drive(live, 0.0)["host"]["ret"]["rally"]
    np.testing.assert_allclose(r["wall"]["n"], Wall(azimuth=180.0).out()[:2], atol=1e-9)
    assert r["hits"] == 0  # the tally begun anew


@pytest.mark.parametrize("msg, why", [({"distance": 100.0}, "distance"), ({"azimuth": "270"}, "azimuth"),
                                      ({"height": float("nan")}, "height"), ({"offset": 50.0}, "offset"),
                                      ({"height": True}, "height")])
def test_a_bad_setup_is_refused_and_changes_nothing(live, monkeypatch, msg, why):
    said: list = []
    monkeypatch.setattr(live, "emit", said.append)
    live._run_command("p", {"type": "rally", **msg})
    assert [m["type"] for m in said] == ["refused"] and said[0]["re"] == "rally" and f"rally: {why}" in said[0]["message"]
    assert live.rally_aim == rallylive.AIM


def test_only_the_tennis_ball_is_the_rallys(live, monkeypatch):
    monkeypatch.setattr(live, "ball", "golf")
    said: list = []
    monkeypatch.setattr(live, "emit", said.append)
    live._run_command("p", {"type": "mode", "mode": "rally"})
    assert [m["re"] for m in said] == ["mode"] and "tennis" in said[0]["message"]
    assert live.mode == "idle" and wall_on(live) == 0.0


def test_hello_has_the_setup_and_its_ranges(live):
    h = live.hello()["rally"]
    assert h["aim"] == rallylive.AIM and h["ball"] == "tennis"
    assert h["range"]["distance"] == [250.0, 600.0] and h["range"]["height"] == [400.0, 1500.0]


# ---- the tally on the mode alone (tests/test_rally_host.py's fixtures) ----


@pytest.fixture
def tallied(cam):  # noqa: F811 — the fixture imported above, used by name
    r = Tallied(BALL, cam, SETUP)
    r.paths = r._rest(0.0, 0.0)
    return r


def test_a_strike_that_connects_counts_and_one_that_misses_ends_the_rally(tallied):
    st, x = _strike(tallied)
    _ball_at(tallied, st.t_c, st.C, st.v_in, x[6:9])
    tallied._reseed(st, None)
    y = tallied.tally
    assert (y["hits"], y["streak"], y["end"]) == (1, 1, None) and y["miss"] < 5.0 and y["t"] == st.t_c
    tallied.reseeded = None
    _ball_at(tallied, st.t_c, st.C + [100.0, 0.0, 0.0], st.v_in)  # the next ball is not where the strike is
    tallied._reseed(st, None)
    assert (y["hits"], y["streak"], y["best"], y["last"], y["end"], y["rallies"]) == (1, 0, 1, 1, "miss", 1)
    assert y["miss"] > 50.0
    assert tallied.state(0.0)["rally"]["best"] == 1  # (state: the best including a rally under way)


def test_a_dribble_keeps_the_rally_but_is_no_hit(tallied):
    st, x = _strike(tallied)
    st.kind = "dribble"  # pyright: ignore[reportAttributeAccessIssue] — as host/rallier.py tags a plan
    _ball_at(tallied, st.t_c, st.C, st.v_in, x[6:9])
    tallied._reseed(st, None)
    y = tallied.tally
    assert (y["hits"], y["streak"]) == (0, 0) and y["t"] == st.t_c and y["end"] is None


def test_a_rally_with_no_connected_strike_for_a_while_is_lost(tallied):
    st, x = _strike(tallied)
    _ball_at(tallied, st.t_c, st.C, st.v_in, x[6:9])
    tallied._reseed(st, None)
    t = st.t_c

    class Host:  # (the tick: Return's pose needs only its setpoint and trim)
        setpoint = np.zeros(6)
        trim = None
        cal = None

        def belief(self, t):
            return np.eye(3), None

    tallied.pose(t + TIMEOUT - 0.1, Host())
    assert tallied.tally["streak"] == 1
    tallied.pose(t + TIMEOUT + 0.1, Host())
    assert tallied.tally["streak"] == 0 and tallied.tally["end"] == "lost" and tallied.tally["last"] == 1


def test_changing_the_ball_in_the_mode_says_to_leave_it_first(live, monkeypatch):
    live._apply({"type": "mode", "mode": "rally"})
    drive(live, 0.0)
    said: list = []
    monkeypatch.setattr(live, "emit", said.append)
    live._run_command("p", {"type": "sim", "action": "kind", "kind": "golf"})
    assert [m["type"] for m in said] == ["refused"] and "leave Rally first" in said[0]["message"], said
    assert live.mode == "rally" and live.ball == "tennis"


def test_a_setup_whose_way_is_refused_later_puts_the_old_one_back(live, monkeypatch):
    """The way home certified on the worker (host/certify.py) refused after configure returned: the old setup is the session's again."""
    from types import SimpleNamespace

    from host import certify

    live._apply({"type": "mode", "mode": "rally"})
    drive(live, 0.0)
    old = dict(live.rally_aim)
    job = SimpleNamespace(undo=None, re="mode")
    monkeypatch.setattr(live, "_set_mode", lambda mode, page=None: setattr(live.certifier, "job", job))
    monkeypatch.setattr(live.certifier, "job", None)
    monkeypatch.setattr(live, "emit", [].append)
    rallylive.configure(live, {"distance": 400.0})
    assert live.rally_aim["distance"] == 400.0 and job.undo is not None
    certify._refuse(live, job, "cancelled: test")  # pyright: ignore[reportArgumentType]  # a stand-in with the one field (undo) it reads
    assert live.rally_aim == old
