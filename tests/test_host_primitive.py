"""The disturbance primitive (host/world/primitive.py): every recipe is one, lowering it gives the recipe's own event
(the battery's numbers cannot move), and the live kinds the gestures use — a streamed hand, a held push, a kick
and a push on the ball, the table's jolt — act, are capped and end, on the simulated machine as the emulator serves
them (host/emu/worldwire.py, in this process: tests/simworld.py)."""

import numpy as np
import pytest

from host.world import disturb
from hw.ball import BALLS
from host.world.ballcaps import G, hit_cap, stream_cap
from host.world.recipes import ALL, resolve
from host.world.primitive import STREAM, TTL, expand, lower, phrase
from tests.simworld import World

RNG = np.random.default_rng(0)
R = 80.0


@pytest.mark.parametrize("name", list(ALL))  # the presets and the gestures (press, drag): a gesture is a primitive too
def test_a_recipe_is_its_primitive(name):
    ev = resolve({"kind": name, **({"seed": 3} if name == "wind" else {})}, RNG, R)
    again = resolve(lower(expand(ev)), RNG, R)
    for k in ev:
        if k not in ("cmd", "label", "kind"):  # names, not loads
            assert again.get(k) == ev[k] or again.get(k) == pytest.approx(ev[k]), (name, k, ev[k], again.get(k))
    assert phrase(ev)


def test_lowering_refuses_what_has_no_meaning():
    with pytest.raises(ValueError):
        lower({"target": "ball", "kind": "torque", "profile": "impulse"})
    with pytest.raises(ValueError):
        lower({"target": "ball", "kind": "force", "profile": "periodic", "size": 0.1})
    with pytest.raises(ValueError):
        lower({"target": "base", "kind": "accel", "profile": "hold", "size": 1.0})  # without a duration: never ends
    # the vocabulary
    ev = resolve(lower({"target": "plate", "kind": "force", "profile": "impulse", "size": 0.04, "point": [30, -12],
                        "dir": [0, 0, -1]}), RNG, R)
    assert phrase(ev) == "Tap 0.04 N·s @ (30, −12)"


@pytest.fixture(scope="module")
def live():
    w = World(seed=5)
    w.advance(0.3)
    return w


def _go(w, seconds):
    """`seconds` on, then the next world report's disturbances."""
    w.advance(seconds)
    return w.report()["disturb"]


def _apply(w, msg: dict) -> dict:
    """A page's sim.disturb / stream / undisturb as the emulator takes it; refused: ValueError, as the page is told."""
    r = w.wire.command({k: v for k, v in msg.items() if k != "type"})
    if "refused" in r:
        raise ValueError(r["refused"])
    return r


def _last(d):
    return d["events"][-1]


def test_a_held_push_stays_until_stopped(live):
    _go(live, 0.05)
    _apply(live, {"type": "sim", "action": "disturb", "target": "plate", "kind": "force", "profile": "hold", "size": 5.0,
                 "dir": [1, 0, 0], "point": [0, 0], "rise": 0.05})
    d = _go(live, 3.0)  # far past any timed push
    e = _last(d)
    assert e["live"] and e["open"] and e["now"] == pytest.approx(5.0, abs=1e-3)
    _apply(live, {"type": "sim", "action": "undisturb", "id": e["id"]})
    assert not _last(_go(live, 0.05))["live"]


def test_a_stream_follows_the_page_is_capped_and_ends_when_it_goes_quiet(live):
    _go(live, 0.05)
    _apply(live, {"type": "sim", "action": "disturb", "target": "plate", "kind": "force", "profile": "stream",
                 "dir": [1, 0, 0], "point": [20, 0]})
    e = _last(_go(live, 0.01))
    assert e["live"] and e["now"] == pytest.approx(0, abs=1e-6)
    _apply(live, {"type": "sim", "action": "stream", "id": e["id"], "vec": [0, 3.0, 0]})
    d = _go(live, 0.02)
    assert _last(d)["now"] == pytest.approx(3.0, abs=1e-3) and np.array(d["applied"]["now"])[1] == pytest.approx(3.0, abs=1e-3)
    _apply(live, {"type": "sim", "action": "stream", "id": e["id"], "vec": [1e4, 0, 0]})
    assert _last(_go(live, 0.02))["now"] == pytest.approx(STREAM["force"], abs=1e-3)  # a wild drag is held to the cap
    d = _go(live, TTL + 0.3)  # nobody feeds it
    assert not _last(d)["live"] and "Push" in _last(d)["say"]
    with pytest.raises(ValueError):
        _apply(live, {"type": "sim", "action": "stream", "id": e["id"], "vec": [1, 0, 0]})  # it ended


def test_the_ball_is_kicked_and_pushed(live):
    p = live.plant
    p.place_ball((0.0, 0.0))
    _go(live, 0.05)
    v0 = p.ball_state()["vel"].copy()
    _apply(live, {"type": "sim", "action": "disturb", "target": "ball", "kind": "force", "profile": "impulse",
                 "size": 0.01, "dir": [1, 0, 0]})
    v1 = p.ball_state()["vel"]
    assert (v1 - v0)[0] > 100  # 0.01 N·s on 46 g: ~220 mm/s
    _apply(live, {"type": "sim", "action": "disturb", "target": "ball", "kind": "force", "profile": "stream", "dir": [0, 1, 0]})
    e = _last(_go(live, 0.01))
    _apply(live, {"type": "sim", "action": "stream", "id": e["id"], "vec": [0, 0.02, 0]})
    assert p.push[1] == pytest.approx(0.02)
    _apply(live, {"type": "sim", "action": "undisturb"})
    assert not p.push.any()


def test_the_table_jolts(live):
    _go(live, 0.05)
    _apply(live, {"type": "sim", "action": "disturb", "target": "base", "kind": "accel", "profile": "impulse", "size": 0.05,
                 "dir": [1, 0, 0]})
    d = _go(live, 0.05)
    assert _last(d)["on"] == "base" and _last(d)["say"].startswith("Tap")


def test_gestures_are_held_to_their_caps(live):
    n = len(live.wire.d.events)
    for bad in ({"target": "plate", "kind": "force", "profile": "hold", "size": 1e3, "dir": [1, 0, 0]},
                {"target": "plate", "kind": "force", "profile": "impulse", "size": 30.0, "dir": [0, 0, -1]},
                {"target": "ball", "kind": "force", "profile": "hold", "size": 5.0, "dir": [1, 0, 0]}):
        with pytest.raises(ValueError):
            _apply(live, {"type": "sim", "action": "disturb", **bad})
    assert len(live.wire.d.events) == n


def test_a_ball_takes_a_wind_and_a_kick_in_proportion_to_its_own_weight():
    """host/world/ballcaps.py: the cap is a fraction of the ball's weight (a force of m·g·sin(tilt) is the most the plate's cone
    holds, whatever the ball's k), a kick's is its speed × its mass: a lighter ball is given less, not the same newtons."""
    golf, pp, tilt = BALLS["golf"], BALLS["pingpong"], 10.9
    assert stream_cap(golf, tilt) == pytest.approx(0.3 * golf.mass * G * np.sin(np.radians(tilt)))
    a_roll = stream_cap(golf, tilt) / (golf.mass * (1 + golf.k))  # the rolling acceleration it makes: under the ladder's 0.476
    assert 0.3 < a_roll < 0.476
    assert stream_cap(pp, tilt) / pp.mass == pytest.approx(stream_cap(golf, tilt) / golf.mass)  # the same acceleration
    assert hit_cap(pp) / pp.mass == pytest.approx(hit_cap(golf) / golf.mass) == pytest.approx(0.5)  # the same speed
    g = disturb.hello(800.0, pp, tilt)["gesture"]  # the page is told this machine's
    assert g["stream"]["ball"] == stream_cap(pp, tilt) and g["hit"]["ball"] == hit_cap(pp)
    assert g["stream"]["force"] == STREAM["force"]


def test_the_ball_is_held_to_its_cap_and_the_frame_says_it(live):
    """The boundary on the live golf ball: the cap is accepted as a hold or a stream, 1 % over it is refused, a streamed
    level past it is held to it; the frames carry the ball's caps for the page."""
    live.plant.place_ball((0.0, 0.0))
    d = live.wire.d
    cap, hit = d.stream_cap("ball"), d.hit_cap("ball")
    assert cap == pytest.approx(stream_cap(BALLS["golf"], d.tilt)) and hit == pytest.approx(hit_cap(BALLS["golf"]))
    n = len(d.events)
    for profile in ("hold", "stream"):
        _apply(live, {"type": "sim", "action": "disturb", "target": "ball", "kind": "force", "profile": profile,
                     "size": cap, "dir": [1, 0, 0]})
        with pytest.raises(ValueError):
            _apply(live, {"type": "sim", "action": "disturb", "target": "ball", "kind": "force", "profile": profile,
                         "size": cap * 1.01, "dir": [1, 0, 0]})
        _apply(live, {"type": "sim", "action": "undisturb"})  # one force on the ball at a time
    assert len(d.events) == n + 2  # the two at the cap, none past it
    _apply(live, {"type": "sim", "action": "disturb", "target": "ball", "kind": "force", "profile": "impulse", "size": hit,
                 "dir": [1, 0, 0]})
    with pytest.raises(ValueError):
        _apply(live, {"type": "sim", "action": "disturb", "target": "ball", "kind": "force", "profile": "impulse",
                     "size": hit * 1.01, "dir": [1, 0, 0]})
    _apply(live, {"type": "sim", "action": "disturb", "target": "ball", "kind": "force", "profile": "stream", "dir": [0, 1, 0]})
    e = _last(_go(live, 0.01))
    _apply(live, {"type": "sim", "action": "stream", "id": e["id"], "vec": [0, 10 * cap, 0]})
    assert live.plant.push[1] == pytest.approx(cap)  # a wild drag is held
    _apply(live, {"type": "sim", "action": "undisturb"})
    assert _go(live, 0.01)["cap"] == {"stream": round(cap, 6), "hit": round(hit, 6)}


def test_a_stream_without_an_id_is_the_newest_and_end_ends_it(live):
    """The page does not know the event's id (it learns it a frame later): `stream` without one is the newest live
    stream, `end` ends it, and an end after it ended by itself is not an error."""
    _go(live, 0.05)
    _apply(live, {"type": "sim", "action": "disturb", "target": "plate", "kind": "force", "profile": "stream", "point": [0, 0]})
    _apply(live, {"type": "sim", "action": "stream", "vec": [0, 2.0, 0]})
    e = _last(_go(live, 0.02))
    assert e["live"] and e["now"] == pytest.approx(2.0, abs=1e-3)
    _apply(live, {"type": "sim", "action": "stream", "end": True})
    assert not _last(_go(live, 0.02))["live"]
    _apply(live, {"type": "sim", "action": "stream", "end": True})  # nothing live: quietly nothing
    with pytest.raises(ValueError):
        _apply(live, {"type": "sim", "action": "stream", "vec": [1, 0, 0]})  # a level for nothing: refused


def _msg(**kw):
    return {"type": "sim", "action": "disturb", **kw}


def test_the_hands_other_targets_act_and_end(live):
    """What gesture.js sends for the rim (a twist stream), the table (a slide, a shake loop), a held torque, a loop
    on the plate and a dropped weight: each is accepted, acts as its words say, and `undisturb` takes it off."""
    _apply(live, {"type": "sim", "action": "undisturb"})
    _go(live, 0.05)
    _apply(live, _msg(target="plate", kind="torque", profile="stream", dir="yaw"))
    _apply(live, {"type": "sim", "action": "stream", "vec": [0, 0, -1.5]})
    e = _last(_go(live, 0.01))
    assert e["on"] == "torque" and e["say"].startswith("Twist") and e["axis"] == pytest.approx([0, 0, -1])
    _apply(live, {"type": "sim", "action": "stream", "end": True})
    _apply(live, _msg(target="base", kind="accel", profile="stream", dir=[1, 0, 0]))
    _apply(live, {"type": "sim", "action": "stream", "vec": [4, 0, 0]})
    assert _last(_go(live, 0.01))["say"].startswith("Shake")
    _apply(live, {"type": "sim", "action": "stream", "end": True})
    _apply(live, _msg(target="plate", kind="torque", profile="hold", size=2.0, dir=[0, 0, -1]))
    assert _last(_go(live, 0.01))["say"].startswith("Twist")
    _apply(live, _msg(target="base", kind="accel", profile="periodic", size=3.0, f=1.0, f1=4.0, T=20, dir=[0.6, 0.8, 0]))
    assert _last(_go(live, 0.01))["say"].startswith("Shake chirp")
    _apply(live, _msg(target="plate", kind="force", profile="periodic", size=2.0, f=1.8, T=20, point=[10, 5], dir=[1, 0, 0]))
    assert _last(_go(live, 0.01))["say"] == "Sine 2 N 1.8 Hz @ (10, 5)"
    _apply(live, _msg(target="plate", kind="mass", size=0.2, point=[-60, 50]))
    assert _go(live, 0.01)["weight"] is not None
    _apply(live, {"type": "sim", "action": "undisturb"})
    d = _go(live, 0.05)
    assert not [e for e in d["events"] if e["live"]] and d["weight"] is None
