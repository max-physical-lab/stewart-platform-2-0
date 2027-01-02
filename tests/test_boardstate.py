"""host/safety/boardstate.py: every state is reached by its own facts, the layers' order decides when several hold, and every state has its
words; host/machine/absent.py: an open's failure is sorted into its cause (what the board state reads while no session is open)."""

import json
from dataclasses import replace
from pathlib import Path

import pytest

from core import owner
from host.cal.calstore import Conflict
from hwc.motor.linkvocab import LinkError, PortOpenError
from host.machine.absent import CAUSES, AbsentMachine
from host.served.relink import cause_of
from host.client.digest import digest
from host.safety.powerrules import HELD_HINTS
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
    ("link_down", Facts(link_lost="silent", state="fault", fault="no reply")),
    ("booting", Facts(state="booting", pose_lost="no reads yet")),
    ("fault", Facts(state="fault", fault="leg 3 tripped", held="turn_doubt: x")),
    ("enabling", Facts(state="enabling")),
    ("clearing", Facts(state="clearing")),
    ("pose_unknown", Facts(state="off", pose_lost="folded", qok=0)),
    (
        "no_motor_power",
        Facts(state="fault", fault="no reply", unread=(0, 1, 2, 3, 4, 5)),
    ),  # cut mid-session: the supply, not "Clear"
    ("legs_unread", Facts(state="off", unread=(3,))),  # an open session's NaN leg: never "off: Enable may be pressed"
    ("booting", Facts(state="booting", unread=(0, 1, 2, 3, 4, 5))),  # booting reads nothing yet, by design
    ("position_lost", Facts(state="on", qok=0b011111)),  # on, a leg reset: not "on, holding"
    ("position_lost", Facts(state="off", qok=0b111011, held="turn_doubt: x")),
    ("turn_doubt", Facts(state="off", held="turn_doubt: continuity leg 3 k=+1")),
    ("rotation_alarm", Facts(state="stopped", held="rotation_alarm: x", tripped="x")),
    ("cal_pending", Facts(state="stopped", held="cal_pending: rezero 7 outcome unknown")),
    ("off", Facts(state="off")),
    (
        "tripped",
        Facts(state="stopped", tripped="the commanded crank accelerates 31,000 deg/s²"),
    ),  # a guard's stop: the hub serves on (#417)
    ("stopped", Facts(state="stopped")),
    ("on", Facts(state="on", mode="idle")),
    (
        "on",
        Facts(state="on", tripped="x"),
    ),  # (Enable again: the trip is the runner's to clear; never shown over a driven machine)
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


def test_every_state_is_reached_and_has_its_words_in_a_known_layer():
    assert {c[0] for c in CASES} == set(STATES)
    for s in STATES.values():
        assert s["layer"] in LAYERS and s["means"]


def test_the_states_are_in_layer_order():
    """STATES is listed top layer first (the order classify checks)."""
    order = [LAYERS.index(s["layer"]) for s in STATES.values()]
    assert order == sorted(order)


def test_the_frame_block_names_its_legs_and_why():
    b = classify(Facts(state="off", fault="legs [2, 4] give no read", unread=(2, 4)))
    assert b["state"] == "legs_unread" and b["legs"] == [2, 4]
    # the power came back with leg 4's cable off: that leg is named, not the supply
    dark = Facts(state="fault", fault="no reply", unread=(0, 1, 2, 3, 4, 5), motor="on")
    b = classify(replace(dark, back=(0, 1, 2, 3, 5)))
    assert (b["state"], b["legs"]) == ("legs_unread", [4]) and "no answer from the drive of legs [4]" in str(b["why"])
    assert classify(replace(dark, back=(0, 1), motor="off"))["state"] == "no_motor_power"
    assert classify(Facts(state="off", qok=0b111011))["legs"] == [2]
    assert classify(Facts(state="on", mode="move")) == {"state": "running", "why": "move", "legs": []}


def test_an_open_failure_is_sorted_into_its_cause():
    assert cause_of(machsel.NoDevice("no USB device")) == "no_board"
    assert cause_of(owner.Owned("held by pid 7")) == "port_held"
    assert cause_of(Conflict("the lock stayed taken", "locked")) == "port_held"
    assert cause_of(machsel.MachineRefused("calibration gate")) == "refused"
    assert cause_of(NotReady("not ready", [0, 1, 2, 3, 4, 5], link="silent")) == "no_answer"
    assert cause_of(LinkError("no status")) == "no_answer"
    assert cause_of(PortOpenError("locked", busy=True)) == "port_held"
    assert cause_of(PortOpenError("no such file", gone=True)) == "no_board"
    assert cause_of(PortOpenError("permission denied")) == "refused"
    m = AbsentMachine("first")
    m.update("the G474 sent nothing", cause_of(LinkError("x")))
    assert (m.cause, m.why) == ("no_answer", "the G474 sent nothing")
    assert m.reason() == ("no_answer", "the G474 sent nothing")
    assert set(CAUSES) == {"no_board", "port_held", "refused", "no_answer", "restarting"}


ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests" / "board_states.json"


def generated() -> dict[str, str]:
    """The page's copy (tools/regen.py writes it and judges it stale; tests/control_boardstate.test.mjs reads it)."""
    return {str(FIXTURE.relative_to(ROOT)): json.dumps({k: v["layer"] for k, v in STATES.items()}, indent=2) + "\n"}


def test_an_agent_reads_every_state_by_the_host_s_own_name():
    """The CLI's `state` is frame.board.state itself; what stands in the way of the machine also says what it means."""
    frame = {
        "t": 1.0,
        "driver": None,
        "lease": {},
        "host": {"mode": "idle", "pose": [0.0] * 6, "power": {"state": "off", "drives": ["off"] * 6, "fault": None}},
    }
    for state, row in STATES.items():
        d = digest({**frame, "board": {"state": state, "why": "the host's reason", "legs": []}})
        assert d["state"] == state
        assert d.get("means") == (None if row["layer"] == "ready" else row["means"])
        assert ("state_why" in d) == (row["layer"] in ("host", "connection", "drives"))


def test_every_hold_is_a_state_by_the_same_name():
    """A hold on a machine that is on is said beside the state (`held`): its code is a state's name, so page and CLI word it from one row."""
    assert set(HELD_HINTS) <= set(STATES)
