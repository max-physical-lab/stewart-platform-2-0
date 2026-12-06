"""host/safety/boardstate.py: every state is reached by its own facts, the layers' order decides when several hold, and every state has its
words; host/machine/absent.py: an open's failure is sorted into its cause (what the board state reads while no session is open)."""

import pytest

from core import owner
from host.cal.calstore import Conflict
from host.link.linkio import LinkError, PortOpenError
from host.machine.absent import CAUSES, AbsentMachine
from host.served.relink import cause_of
from host.safety.boardstate import LAYERS, STATES, Facts, classify
from host.session import machsel
from host.session.ready import NotReady

CASES = [
    ("host_dead", Facts(host_dead="tick died", absent="no_board")),
    ("no_board", Facts(absent="no_board", absent_why="no USB device")),
    ("port_held", Facts(absent="port_held")),
    ("refused", Facts(absent="refused")),
    ("restarting", Facts(absent="restarting")),
    ("no_answer", Facts(absent="no_answer")),
    ("no_motor_power", Facts(absent="unread", unread=(0, 1, 2, 3, 4, 5))),
    ("legs_unread", Facts(absent="unread", unread=(2, 4))),
    ("link_down", Facts(link_lost="silent", state="fault", fault="no reply")),
    ("booting", Facts(state="booting", pose_lost="no reads yet")),
    ("fault", Facts(state="fault", fault="leg 3 tripped", held="turn_doubt: x")),
    ("enabling", Facts(state="enabling")),
    ("clearing", Facts(state="clearing")),
    ("pose_unknown", Facts(state="off", pose_lost="folded", qok=0)),
    ("no_motor_power", Facts(state="fault", fault="no reply", unread=(0, 1, 2, 3, 4, 5))),  # cut mid-session: the supply, not "Clear"
    ("legs_unread", Facts(state="off", unread=(3,))),  # an open session's NaN leg: never "off: Enable may be pressed"
    ("booting", Facts(state="booting", unread=(0, 1, 2, 3, 4, 5))),  # booting reads nothing yet, by design
    ("position_lost", Facts(state="on", qok=0b011111)),  # on, a leg reset: not "on, holding"
    ("position_lost", Facts(state="off", qok=0b111011, held="turn_doubt: x")),
    ("turn_doubt", Facts(state="off", held="turn_doubt: continuity leg 3 k=+1")),
    ("cal_pending", Facts(state="stopped", held="cal_pending: rezero 7 outcome unknown")),
    ("off", Facts(state="off")),
    ("tripped", Facts(state="stopped", tripped="the commanded crank accelerates 31,000 deg/s²")),  # a guard's stop: the hub serves on (#417)
    ("stopped", Facts(state="stopped")),
    ("on", Facts(state="on", mode="idle")),
    ("on", Facts(state="on", tripped="x")),  # (Enable again: the trip is the runner's to clear; never shown over a driven machine)
    ("running", Facts(state="on", mode="stream")),
]


@pytest.mark.parametrize(("want", "facts"), CASES, ids=[c[0] for c in CASES])
def test_each_state_from_its_facts_the_higher_layer_first(want, facts):
    assert classify(facts)["state"] == want


def test_the_schema_names_every_state_and_only_them():
    import json
    from pathlib import Path

    schema = json.loads((Path(__file__).resolve().parents[1] / "host/schema/page.schema.json").read_text())["$defs"]
    assert schema["frame_ext"]["properties"]["board"]["properties"]["state"]["enum"] == list(STATES)
    assert schema["hello_ext"]["properties"]["boardStates"]["properties"]["states"]["required"] == list(STATES)


def test_every_state_is_reached_and_has_its_words_in_a_known_layer():
    assert {c[0] for c in CASES} == set(STATES)
    for s in STATES.values():
        assert s["layer"] in LAYERS and s["title"] and s["means"] and s["tone"] in ("alarm", "warn", "down", "cool", "hot", "fine", "live")


def test_the_states_are_in_layer_order():
    """STATES is listed top layer first (the order classify checks): a page lists them as they are judged."""
    order = [LAYERS.index(s["layer"]) for s in STATES.values()]
    assert order == sorted(order)


def test_the_frame_block_names_its_legs_and_why():
    b = classify(Facts(absent="unread", absent_why="not ready after 15 s", unread=(2, 4)))
    assert b == {"state": "legs_unread", "why": "not ready after 15 s", "legs": [2, 4]}
    assert classify(Facts(state="off", qok=0b111011))["legs"] == [2]
    assert classify(Facts(state="on", mode="move")) == {"state": "running", "why": "move", "legs": []}


def test_an_open_failure_is_sorted_into_its_cause():
    assert cause_of(machsel.NoDevice("no USB device")) == ("no_board", [])
    assert cause_of(owner.Owned("held by pid 7")) == ("port_held", [])
    assert cause_of(Conflict("the lock stayed taken", "locked")) == ("port_held", [])
    assert cause_of(machsel.MachineRefused("calibration gate")) == ("refused", [])
    assert cause_of(NotReady("not ready", [0, 1, 2, 3, 4, 5])) == ("unread", [0, 1, 2, 3, 4, 5])
    assert cause_of(NotReady("not ready", [0, 1, 2, 3, 4, 5], link="silent")) == ("no_answer", [])
    assert cause_of(LinkError("no status")) == ("no_answer", [])
    assert cause_of(PortOpenError("locked", busy=True)) == ("port_held", [])
    assert cause_of(PortOpenError("no such file", gone=True)) == ("no_board", [])
    assert cause_of(PortOpenError("permission denied")) == ("refused", [])
    m = AbsentMachine("first")
    e = NotReady("motor power off", [0, 1, 2, 3, 4, 5])
    m.update(str(e), *cause_of(e))
    assert (m.cause, m.legs, m.why) == ("unread", [0, 1, 2, 3, 4, 5], "motor power off")
    assert m.reason() == ("unread", "motor power off", (0, 1, 2, 3, 4, 5))
    assert set(CAUSES) == {"no_board", "port_held", "refused", "no_answer", "unread", "restarting"}
