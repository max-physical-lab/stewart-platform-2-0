"""`sim <action> --help` says what the action takes and does (host/world/actions.py SIM_HELP, the verb rows' summaries), and the hand does what it
says: every field it takes is named, an unknown one is refused, and `place` sets the ball at rest where asked (a ball left unmentioned keys would be
silently ignored: an agent asked for `place height=100` and read the unchanged ball as a world that does not fall)."""

from __future__ import annotations

import numpy as np
import pytest

from host.client import cli
from host.contract.verbtable import VERBS as verbs
from host.world.actions import BALL_ACTIONS, BALL_KEYS, DISTURB_ACTIONS, FLICK, PUSH_S, SIM_HELP
from host.world.kinds import FIELDS, TTL
from hw.ball import BALLS
from tests.simworld import World


def test_every_sim_verb_has_a_help_that_names_its_fields():
    rows = {v.action: v for v in verbs.rows() if v.type == "sim"}
    assert set(rows) >= {*BALL_ACTIONS, *DISTURB_ACTIONS, "preview", "reset", "kind", "pause", "timescale"}
    for action, row in rows.items():
        assert action is not None and row.summary == SIM_HELP[action]
    for action in ("place", "drop", "throw"):
        assert [k for k in BALL_KEYS[action] if f"{k}=" not in SIM_HELP[action]] == [], action
    assert [k for k in sorted(FIELDS) if f"{k}=" not in SIM_HELP["disturb"]] == []
    assert all(f"{k}=" in SIM_HELP["stream"] for k in ("vec", "id", "end"))
    assert all(name in SIM_HELP["kind"] for name in BALLS)
    assert (
        f"{TTL:g} s" in SIM_HELP["stream"]
        and f"{FLICK:g} mm/s" in SIM_HELP["flick"]
        and f"{PUSH_S:g} s" in SIM_HELP["push"]
    )


def test_the_command_lines_help_says_it(capsys):
    for action in ("place", "drop", "throw", "disturb", "stream"):
        with pytest.raises(SystemExit):
            cli.parser().parse_args(["sim", action, "--help"])
        assert " ".join(SIM_HELP[action].split()) in " ".join(capsys.readouterr().out.split()), action


@pytest.fixture(scope="module")
def world():
    w = World(seed=0)
    w.advance(0.2)
    return w


def _ball_on_plate(w) -> tuple[np.ndarray, float]:
    """(the ball's plate (x, y) mm, its centre's height above touching the plate mm)."""
    R, origin = w.plant.plate_frame()
    j = w.plant.m.joint("ball").qposadr[0]
    local = R.T @ (w.plant.d.qpos[j : j + 3] - origin) * 1e3
    return local[:2], float(local[2] - w.plant.plate_top - w.plant.ball.radius * 1e3)


def test_place_sets_the_ball_at_rest_where_asked_and_it_stays_there(world):
    world.ball("place", xy=[30.0, -20.0])
    at, gap = _ball_on_plate(world)
    assert np.allclose(at, [30, -20], atol=0.5) and abs(gap) < 0.5
    world.advance(0.5)
    at, gap = _ball_on_plate(world)
    assert np.linalg.norm(at - [30, -20]) < 15 and abs(gap) < 1.0  # on the plate: nothing to fall through


@pytest.mark.parametrize(
    "act, fields, says",
    [
        ("place", {"height": 100}, "unknown height"),
        ("place", {"xy": [500.0, 0.0]}, "off the plate"),
        ("drop", {"aim": [0, 0]}, "unknown aim"),
        ("drop", {"roll": "verified", "height": 20}, "given alone"),
        ("drop", {"roll": "yes"}, "given alone"),
        ("remove", {"xy": [0, 0]}, "takes no keys"),
        ("flick", {"v": [1, 0]}, "takes no keys"),
    ],
)
def test_a_field_an_action_does_not_take_is_refused(world, act, fields, says):
    with pytest.raises(ValueError, match=says):
        world.ball(act, **fields)


def test_a_drop_needs_only_what_differs_from_its_defaults(world):
    told = world.ball("drop", height=100)
    assert told is not None
    at, gap = _ball_on_plate(world)
    assert np.allclose(at, [0, 0], atol=0.5) and gap == pytest.approx(100, abs=0.5)
