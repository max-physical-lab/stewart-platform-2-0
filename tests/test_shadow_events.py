"""The link's records as typed events (host/shadow/events.py): the golden frames (tests/fixtures/wire_frames.json) decode to
their events; a frame cut across two records decodes once; HEALTH, FDIAG, the ESP tunnel (AUX, AUXLINE) and the fan and the lamp (FAN, FANSTATE, LIGHT, LIGHTSTATE) are not
events, nor is a MOTION (the shadow's tape host never falls silent); the motor supply (MPWR, MPWRSTATE) is."""

import json
from pathlib import Path

import numpy as np

from host.link import wire
from host.shadow import events as ev
from host.base.eventlog import DOWN, UP

FRAMES = json.loads((Path(__file__).resolve().parent / "fixtures/wire_frames.json").read_text())["frames"]
KIND = {
    "target": ev.Target,
    "power": ev.Power,
    "config": ev.Config,
    "origin": ev.Origin,
    "reply": ev.Reply,
    "status": ev.Status,
    "mpwr": ev.Supply,
    "mpwrstate": ev.SupplyState,
}
UPWARD = {"reply", "status", "health", "auxline", "fanstate", "lightstate", "mpwrstate", "followdiag"}
NOT_EVENTS = {
    "health",
    "aux",
    "auxline",
    "fan",
    "fanstate",
    "light",
    "lightstate",
    "motion",
    "followdiag",
}  # HEALTH, a follow fault's diagnosis, the ESP tunnel, the fan and the lamp, a host-silence hold's end (host/shadow/events.py event)
EVENTFUL = [f for f in FRAMES if f["fields"]["type"] not in NOT_EVENTS]


def records(frames, t0=1.0):
    return [
        (t0 + k * 1e-3, UP if f["fields"]["type"] in UPWARD else DOWN, bytes.fromhex(f["hex"]))
        for k, f in enumerate(frames)
    ]


def test_golden_frames_decode_to_typed_events():
    got = ev.Events().feed(records(FRAMES))
    assert [type(e) for e in got] == [KIND[f["fields"]["type"]] for f in EVENTFUL]
    for e, f in zip(got, EVENTFUL, strict=True):
        _carries(e, f["fields"])
    assert isinstance(got[0], ev.Target) and got[0].t_rx == 1.0  # the record's link time


def _carries(e, fields: dict) -> None:
    """The event carries the golden frame's fields (the values the wire decoded to)."""
    if isinstance(e, ev.Target):
        assert np.allclose(e.q, fields["q"])
    elif isinstance(e, ev.Power):
        assert e.action == fields["action"]
    elif isinstance(e, ev.Reply):
        assert e.ok == fields["ok"]
    elif isinstance(e, ev.Status):
        assert e.state == fields["state"] and e.stamp.shape == (6,) and e.q.shape == (6,)
    elif isinstance(e, ev.Supply):
        assert e.level == fields["level"]
    elif isinstance(e, ev.SupplyState):
        assert (e.on, e.ms, e.dwell_ms) == (fields["on"], fields["ms"], fields["dwell_ms"])


def test_a_frame_cut_across_two_records_decodes_once():
    data = bytes.fromhex(FRAMES[0]["hex"])
    e = ev.Events()
    assert e.feed([(1.0, DOWN, data[:7])]) == []
    got = e.feed([(1.001, DOWN, data[7:])])
    assert len(got) == 1 and isinstance(got[0], ev.Target) and got[0].t_rx == 1.001 and e.bad == 0


def test_health_and_the_directions_are_kept_apart():
    status = next(f for f in FRAMES if f["fields"]["type"] == "status")
    target = FRAMES[0]
    e = ev.Events()
    half = bytes.fromhex(status["hex"])
    got = e.feed([(1.0, UP, half[:5]), (1.0, DOWN, bytes.fromhex(target["hex"])), (1.0, UP, half[5:])])
    assert [type(x) for x in got] == [ev.Target, ev.Status]  # the down frame between the up halves does not cut it
    assert ev.event(1.0, object()) is None  # (HEALTH and anything else: no event)
    assert wire.Decoder  # the decoder the replay uses
