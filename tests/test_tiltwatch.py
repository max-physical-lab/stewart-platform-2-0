"""host/calrun/tiltwatch.py: the tilt watch judges each still window as one look (host/rules/zeroswatch.py); CONFIRM_HOLDS looks in a row over the threshold
doubt the zeros once, through zerocheck.owe (which refuses Enable), and while the motor is powered the plate holds where it is. A healthy plate doubts
nothing; a busy, faulted, streamed, moving or stale one is not read."""

from __future__ import annotations

import dataclasses
import asyncio
import json
import os
import threading
from types import SimpleNamespace

import numpy as np
import pytest
from kin.crank import CrankIK

from host.cal import imucal, zerogate
from host.calrun import consistency, imuwindow, tiltwatch
from host.machine import espaux
from host.rules import zeroswatch
from host.session.basicmodes import Hold, at_rest
from tests.built import fresh_rig
from tests.livestub import live_stub
from tests.realws import emu_server, enable_on, next_msg, pumping, run, until


@pytest.fixture
def rig():
    r = fresh_rig()
    return CrankIK(r), dataclasses.replace(
        imucal.ideal(r), r_mm=np.zeros(3)
    )  # the lever arm is stored (the look needs it)


def sensor_g(rig, q):
    """What the plate IMU feels when the plate is at the crank pose `q` (the sensor's frame, g)."""
    ik, cal = rig
    return np.linalg.inv(cal.A) @ imucal.plate_vertical(ik, cal.up, q)


def watch_of(
    monkeypatch,
    rig,
    tmp_path,
    q_reported,
    g_reads,
    *,
    mode="idle",
    fault="",
    streaming=False,
    stale=False,
    powered=False,
    move=None,
    legs=None,
):
    """A tilt watch on a session whose encoders read `q_reported` and whose IMU reads `g_reads`. `move(status, between)` (optional) runs inside the
    window's reads and may move the crank. The file is stubbed; owe is recorded and sets the flag as the file write would; `held` records the holds.
    `legs`: the host's identified legs (`host.ik`, the control's); the CAD ones stay `host.cad`."""
    ik, cal = rig
    status = SimpleNamespace(
        q=np.asarray(q_reported, float), state="stopped", drives=("on" if powered else "off",) * 6, fault=fault
    )
    machine = SimpleNamespace(
        status=lambda: status,
        link=None,
        lost=None,
        zeros_unverified=None,
        zeros_injected=None,
        motor_supply=lambda: "on" if powered else "off",
    )
    session = SimpleNamespace(
        mode=mode,
        machine=machine,
        calib=SimpleNamespace(zero_error=np.zeros(6)),
        host=SimpleNamespace(ik=legs or ik, cad=ik, mode=SimpleNamespace() if mode == "run" else Hold(label=mode)),
    )
    held: list[str] = []
    live = live_stub(session=session, hold=held.append)
    monkeypatch.setattr(tiltwatch, "store", lambda s: SimpleNamespace(read=lambda: {}, history=lambda: []))
    monkeypatch.setattr(tiltwatch.imucal, "of", lambda doc: cal)
    monkeypatch.setattr(tiltwatch.imucal, "stale", lambda history: stale)
    monkeypatch.setattr(espaux, "streaming", lambda m: streaming)
    monkeypatch.setattr(espaux, "stream_gate", lambda m: None)

    def samples(m, between=None):
        if move is not None:
            move(status, between)
        elif between is not None:
            between()
        return np.linspace(0.0, 1.0, 100), np.tile(np.asarray(g_reads, float), (100, 1))

    monkeypatch.setattr(tiltwatch, "samples", samples)
    owed: list[str] = []

    def owe(s, why, hold=None):
        owed.append(why)
        s.machine.zeros_unverified = why
        if hold is not None:
            hold(why)

    monkeypatch.setattr(tiltwatch.zerocheck, "owe", owe)
    return tiltwatch.TiltWatch(live, tmp_path), session, owed, held


def ten_degrees_off(rig):
    """The encoders read zero; the plate sits 10° of crank away: (encoder reads, the IMU's gravity)."""
    q_enc = np.zeros(6)
    q_plate = q_enc.copy()
    q_plate[0] = np.radians(10.0)
    return q_enc, sensor_g(rig, q_plate)


def test_a_still_plate_that_agrees_with_its_encoders_reads_ok_and_doubts_nothing(monkeypatch, rig, tmp_path):
    q = np.zeros(6)
    w, session, owed, held = watch_of(monkeypatch, rig, tmp_path, q, sensor_g(rig, q))
    assert [w.sample() for _ in range(4)] == ["ok"] * 4
    assert owed == [] and held == [] and session.machine.zeros_unverified is None
    assert w.live.consistency.view(session.machine)["by"] == {
        "imu": {"agreed": True, "age_s": 0.0}
    }  # (each look is the verdict's, #1120)
    logged = [json.loads(ln) for ln in (tmp_path / tiltwatch.LOG).read_text().splitlines()]
    assert len(logged) == 4 and logged[0]["q"] == q.tolist() and logged[0]["status"] == "ok"
    # every look carries its residual's direction and what held the plate (#1085): a still, agreeing plate turns by ~0 about x and y
    assert all(len(r["turn_deg"]) == 2 and np.hypot(*r["turn_deg"]) <= r["residual_deg"] + 1e-3 for r in logged)
    assert logged[0]["drives"] == ["off"] * 6 and logged[0]["supply"] == "off"


def test_three_looks_in_a_row_over_the_threshold_doubt_the_zeros_once_and_refuse_enable(monkeypatch, rig, tmp_path):
    ik, cal = rig
    q_enc, g = ten_degrees_off(rig)
    # the precondition is the look itself: this window is over the threshold at its own pose
    t = np.linspace(0.0, 1.0, 100)
    assert (
        zeroswatch.look_residual_deg(cal, ik, t, np.tile(q_enc, (100, 1)), np.tile(g, (100, 1)), fresh=True)
        > zeroswatch.THRESHOLD_DEG
    )
    w, session, owed, held = watch_of(monkeypatch, rig, tmp_path, q_enc, g)
    assert [w.sample() for _ in range(3)] == ["suspect", "suspect", "doubt"]
    verdict = w.live.consistency.view(session.machine)
    assert (
        verdict["by"]["imu"]["agreed"] is False and not verdict["consistent"] and not verdict["fresh"]
    )  # (a suspect look agrees no more than a doubt)
    row = json.loads((tmp_path / tiltwatch.LOG).read_text().splitlines()[0])
    assert np.hypot(*row["turn_deg"]) == pytest.approx(
        row["residual_deg"], rel=0.05
    )  # the direction's size is the residual (small-angle)
    assert len(owed) == 1 and "tilt watch" in owed[0] and "3 looks in a row" in owed[0]
    assert w.doubts == 1 and "next" in w.snapshot()  # (the snapshot names the CLI remedy)
    assert w.sample() == "doubt" and len(owed) == 1  # (already doubted: the zero check owns the clear, no second write)
    assert "tilt watch" in str(zerogate.gate(w.live))  # Enable is refused on the zeros the watch doubted


class _Leaning:
    """Identified legs whose FK puts the plate 2° of roll off the CAD's (rev >= 2009 legs, no lash: the hub's `host.ik`)."""

    def __init__(self, ik):
        self._ik = ik

    def forward(self, q, guess=None, **k):
        return self._ik.forward(q, *([] if guess is None else [guess]), **k) + np.array([0, 0, 0, 2.0, 0, 0])

    def __getattr__(self, name):
        return getattr(self._ik, name)


def test_the_look_is_judged_on_the_cad_legs_the_threshold_and_the_imu_fit_were_measured_on(monkeypatch, rig, tmp_path):
    """#941: the watch passed the host's identified legs (`host.ik`), while THRESHOLD_DEG (#992: healthy 3-in-a-row max 0.80 deg) and the IMU's fit
    (host/cal/imuid.py) are both on the CAD legs; on the identified ones a healthy rest reads 0.22 -> 0.76 deg (#992), eating the margin. A plate that
    agrees with its encoders on the CAD legs reads ok whatever the control's legs say."""
    ik, cal = rig
    q = np.zeros(6)
    t = np.linspace(0.0, 1.0, 100)
    legs = _Leaning(ik)
    g = sensor_g(rig, q)
    assert (
        zeroswatch.look_residual_deg(cal, legs, t, np.tile(q, (100, 1)), np.tile(g, (100, 1)), fresh=True) > 1.9
    )  # (the premise: they disagree)
    w, *_ = watch_of(monkeypatch, rig, tmp_path, q, g, legs=legs)
    assert [w.sample() for _ in range(3)] == ["ok"] * 3 and w.last is not None and w.last["residual_deg"] < 0.05


@pytest.mark.parametrize(("powered", "holds"), [(True, 1), (False, 0)])
def test_a_doubt_while_powered_holds_the_plate_where_it_is_and_an_unpowered_one_does_not(
    monkeypatch, rig, tmp_path, powered, holds
):
    q_enc, g = ten_degrees_off(rig)
    w, session, owed, held = watch_of(monkeypatch, rig, tmp_path, q_enc, g, powered=powered)
    for _ in range(3):
        w.sample()
    assert len(owed) == 1 and session.machine.zeros_unverified is not None
    assert len(held) == holds and all("tilt watch" in why for why in held)


@pytest.mark.parametrize(
    ("kw", "why"), [({"mode": "run"}, "busy: run"), ({"fault": "x"}, "fault: x"), ({"streaming": None}, "no ESP")]
)
def test_a_plate_that_is_someone_elses_or_has_no_esp_is_not_read(monkeypatch, rig, tmp_path, kw, why):
    q = np.zeros(6)
    w, _, owed, held = watch_of(monkeypatch, rig, tmp_path, q, sensor_g(rig, q), **kw)
    assert w.sample() == tiltwatch.SKIPPED and w.last is not None and w.last["skipped"] == why
    assert owed == [] and held == [] and not (tmp_path / tiltwatch.LOG).exists()


def test_a_plate_that_moves_in_the_window_is_not_judged(monkeypatch, rig, tmp_path):
    q = np.zeros(6)

    def move(st, between):
        st.q = q + np.radians(1.0)

    w, _, owed, _ = watch_of(monkeypatch, rig, tmp_path, q, sensor_g(rig, q), move=move)
    assert w.sample() == tiltwatch.SKIPPED and w.last is not None and w.last["skipped"] == "moved" and owed == []


def test_a_plate_that_moves_and_comes_back_inside_the_window_is_not_judged(monkeypatch, rig, tmp_path):
    """#541: the window's two ends agree, a read between them does not: the plate moved."""
    q = np.zeros(6)

    def move(st, between):
        st.q = q + np.radians(1.0)
        between()  # (a read between: away)
        st.q = q  # (back before the window ends)

    w, _, owed, _ = watch_of(monkeypatch, rig, tmp_path, q, sensor_g(rig, q), move=move)
    assert w.sample() == tiltwatch.SKIPPED and w.last is not None and w.last["skipped"] == "moved" and owed == []


def test_a_hold_is_skipped_when_a_recording_is_turning_the_stream_on(monkeypatch, rig, tmp_path):
    """#541: the watch and a recording's start share the stream's gate; a held gate makes the watch skip, never turn the stream off under it."""
    q = np.zeros(6)
    w, _, _, _ = watch_of(monkeypatch, rig, tmp_path, q, sensor_g(rig, q))
    gate = threading.Lock()
    monkeypatch.setattr(espaux, "stream_gate", lambda m: gate)
    gate.acquire()  # (a recording's start in progress)
    assert w.sample() == tiltwatch.SKIPPED and w.last is not None and w.last["skipped"] == "stream"
    gate.release()
    assert w.sample() == "ok" and gate.acquire(blocking=False)  # (taken for the read, given back after)
    gate.release()


def test_a_stale_calibration_judges_nothing_and_says_so(monkeypatch, rig, tmp_path):
    q = np.zeros(6)
    w, _, owed, _ = watch_of(monkeypatch, rig, tmp_path, q, sensor_g(rig, q), stale=True)
    assert w.sample() == tiltwatch.SKIPPED and w.status == tiltwatch.STALE and owed == []
    assert w.snapshot()["next"] == tiltwatch.REMEASURE


def test_a_newly_stored_imu_level_leaves_stale_without_a_restart(monkeypatch, rig, tmp_path):
    """#1686: `imurec level` stores a new IMU section (the calibration file's rev moves) and
    `tilt.status` leaves `stale` at once, with no hub restart and before the next look."""
    real_stale = imucal.stale
    q = np.zeros(6)
    w, _, owed, _ = watch_of(monkeypatch, rig, tmp_path, q, sensor_g(rig, q), stale=True)
    cal_path = tmp_path / "cal.json"
    cal_path.write_text('{"rev": 2101}')
    entries = [
        SimpleNamespace(rev=2000, keys=("imu",), source="ident:imu", actor="ident:imu"),
        SimpleNamespace(rev=2001, keys=("zero",), source="manual", actor="cal:zero"),
    ]
    stub = SimpleNamespace(path=cal_path, read=lambda: {}, history=lambda: list(entries))
    monkeypatch.setattr(tiltwatch, "store", lambda s: stub)
    monkeypatch.setattr(tiltwatch.imucal, "stale", real_stale)
    assert w.sample() == tiltwatch.SKIPPED and w.status == tiltwatch.STALE and owed == []
    assert w.snapshot()["next"] == tiltwatch.REMEASURE
    entries.append(
        SimpleNamespace(rev=2106, keys=("imu",), source="ident:imu", actor="ident:imu")
    )  # imurec level's store
    cal_path.write_text('{"rev": 2106, "imu": {}}')
    st = cal_path.stat()
    os.utime(cal_path, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000_000))
    snap = w.snapshot()
    assert snap["status"] != tiltwatch.STALE and snap.get("next") != tiltwatch.REMEASURE
    assert w.sample() == "ok" and owed == []


def test_a_same_stamp_rewrite_and_a_replaced_cal_file_are_not_served_the_cached_verdict(monkeypatch, rig, tmp_path):
    """#1686 review: the verdict cache keyed on (mtime_ns, size) alone serves the old verdict over a
    same-size rewrite whose mtime is restored (inside the mtime granularity) and over a replaced file.
    The stamp carries the inode and ctime too, so both land as a new read: each would serve stale here
    under the old key."""
    real_stale = imucal.stale
    q = np.zeros(6)
    w, _, owed, _ = watch_of(monkeypatch, rig, tmp_path, q, sensor_g(rig, q), stale=True)
    cal_path = tmp_path / "cal.json"
    cal_path.write_text('{"rev": 2101}')
    entries = [
        SimpleNamespace(rev=2000, keys=("imu",), source="ident:imu", actor="ident:imu"),
        SimpleNamespace(rev=2001, keys=("zero",), source="manual", actor="cal:zero"),
    ]
    stub = SimpleNamespace(path=cal_path, read=lambda: {}, history=lambda: list(entries))
    monkeypatch.setattr(tiltwatch, "store", lambda s: stub)
    monkeypatch.setattr(tiltwatch.imucal, "stale", real_stale)
    assert w.sample() == tiltwatch.SKIPPED and w.status == tiltwatch.STALE and owed == []
    st0 = cal_path.stat()  # the stamp the cached `stale` verdict was read at

    entries.append(
        SimpleNamespace(rev=2106, keys=("imu",), source="ident:imu", actor="ident:imu")
    )  # a store that makes the calibration fresh again
    cal_path.write_text('{"rev": 2106}')  # (same size as before)
    os.utime(cal_path, ns=(st0.st_atime_ns, st0.st_mtime_ns))  # (mtime restored; ctime cannot be)
    st1 = cal_path.stat()
    assert (st1.st_mtime_ns, st1.st_size) == (st0.st_mtime_ns, st0.st_size) and st1.st_ctime_ns != st0.st_ctime_ns
    assert w.snapshot()["status"] != tiltwatch.STALE  # (the old key served the cached stale here)
    assert w.sample() == "ok" and owed == []

    entries.append(
        SimpleNamespace(rev=3000, keys=("zero",), source="manual", actor="cal:zero")
    )  # the zeros moved again: stale again
    put = tmp_path / "cal.json.put"
    put.write_text('{"rev": 3000}')  # (same size, same mtime as st1's file)
    os.utime(put, ns=(st1.st_atime_ns, st1.st_mtime_ns))
    os.replace(put, cal_path)  # (a replaced file: a new inode under the path)
    assert cal_path.stat().st_ino != st0.st_ino
    assert w.sample() == tiltwatch.SKIPPED and w.status == tiltwatch.STALE and owed == []


def test_the_watch_is_polled_slowly_and_a_suspect_is_looked_at_again_soon(tmp_path):
    supply = ["off"]
    w = tiltwatch.TiltWatch(
        SimpleNamespace(session=SimpleNamespace(machine=SimpleNamespace(motor_supply=lambda: supply[0]))), tmp_path
    )
    assert w.on and w.cadence() == tiltwatch.POLL_S
    w.status = zeroswatch.SUSPECT
    assert w.cadence() == tiltwatch.CONFIRM_S < tiltwatch.POLL_S


def test_powered_a_creep_past_the_threshold_is_doubted_within_the_rest_creep_bound(tmp_path):
    """#1120: held by the drives a leg creeps (0.026°/s worst); the doubt comes within consistency.FRESH_S of the residual crossing the threshold:
    the next look, then CONFIRM_HOLDS - 1 confirmations, each look a window long. Unpowered (or no session) the slow poll stands; a supply that
    cannot be read is looked at as powered."""
    supply = ["on"]

    def read():
        if supply[0] == "raise":
            raise OSError("no health")
        return supply[0]

    w = tiltwatch.TiltWatch(
        SimpleNamespace(session=SimpleNamespace(machine=SimpleNamespace(motor_supply=read))), tmp_path
    )
    worst = (
        w.cadence() + (zeroswatch.CONFIRM_HOLDS - 1) * tiltwatch.CONFIRM_S + zeroswatch.CONFIRM_HOLDS * imuwindow.SECS
    )
    assert w.cadence() == tiltwatch.POWERED_POLL_S and 0 < worst <= consistency.FRESH_S + 1e-9
    supply[0] = "raise"
    assert w.cadence() == tiltwatch.POWERED_POLL_S
    supply[0] = "off"
    assert w.cadence() == tiltwatch.POLL_S
    assert tiltwatch.TiltWatch(SimpleNamespace(session=None), tmp_path).cadence() == tiltwatch.POLL_S


def test_the_verb_arms_and_disarms(monkeypatch, rig, tmp_path):
    q = np.zeros(6)
    w, _, _, _ = watch_of(monkeypatch, rig, tmp_path, q, sensor_g(rig, q))
    live = live_stub(tilt=w)
    assert tiltwatch.verb(live, {"on": False})["on"] is False and tiltwatch.verb(live, {"on": True})["on"] is True
    with pytest.raises(ValueError, match="no ESP IMU watcher"):
        tiltwatch.verb(live_stub(tilt=None), {"on": True})


@pytest.mark.usefixtures("patient_emulator")
def test_the_watch_looks_at_the_plate_a_finished_move_holds(monkeypatch, tmp_path):
    """#1084 (REAL acceptance of 6791582f4): 0 looks in a tour and the 75 s powered still after it, `skipped: busy: move`. A finished move leaves a
    Hold labelled `move` and holding is how work ends, so the watch looks at it. The hub's own session and host; only the IMU's reads are made here."""

    async def go():
        async with emu_server(booted=True) as (c, hub, _):
            pumping(c)
            a = await c.ws_connect("/ws?role=agent")
            await next_msg(a, "hello", 120)
            live = hub.live
            await a.send_str(json.dumps({"type": "claim"}))
            await enable_on(a, live)
            s = live.session
            await a.send_str(json.dumps({"type": "move", "target": [0, 0, 5, 0, 0, 0], "speed": 1.0}))
            await until(lambda: s.mode == "move" and not at_rest(s), 120)
            await until(lambda: at_rest(s), 120)
            assert s.mode == "move"  # (the hold says the run it was left by)
            cal = dataclasses.replace(imucal.ideal(fresh_rig()), r_mm=np.zeros(3))
            g = np.linalg.inv(cal.A) @ imucal.plate_vertical(
                s.host.cad, cal.up, np.asarray(s.machine.status().q, float) + s.calib.zero_error
            )
            monkeypatch.setattr(tiltwatch, "store", lambda _: SimpleNamespace(read=lambda: {}, history=lambda: []))
            monkeypatch.setattr(tiltwatch.imucal, "of", lambda doc: cal)
            monkeypatch.setattr(tiltwatch.imucal, "stale", lambda history: False)
            monkeypatch.setattr(espaux, "stream_state", lambda m: espaux.OFF)
            monkeypatch.setattr(espaux, "stream_gate", lambda m: None)
            monkeypatch.setattr(
                tiltwatch, "samples", lambda m, between=None: (np.linspace(0.0, 1.0, 100), np.tile(g, (100, 1)))
            )
            w = tiltwatch.TiltWatch(live, tmp_path)
            got = await asyncio.to_thread(w.sample)
            assert got == "ok", w.last

    run(go(), 240)


def test_a_look_asked_for_now_comes_at_once_and_the_slow_poll_keeps_the_verdict_fresh(monkeypatch, tmp_path):
    """#1120 with SC9 (host/cal/zerogate.py): a stale verdict at admission asks for a look (consistency.kick) and gets one within its window, not at the
    next poll; unpowered, a poll and its window fit inside consistency.FRESH_S. The stop ends the thread at once."""
    assert tiltwatch.POLL_S + imuwindow.SECS <= consistency.FRESH_S + 1e-9
    looked = threading.Event()
    w = tiltwatch.TiltWatch(SimpleNamespace(session=None, tilt=None), tmp_path)
    monkeypatch.setattr(w, "sample", looked.set)
    consistency.kick(w.live)  # (no tilt watch on the live: nothing asked)
    w.live.tilt = w
    w.start()
    try:
        assert not looked.wait(0.3)  # (the poll is ~29 s: no look of its own yet)
        consistency.kick(w.live)
        assert looked.wait(2.0)
    finally:
        assert w.stop() and w.ended()
