"""Calibration provenance: every version the store writes names its source, its verb, the lease holder who asked and the page; a
re-zero's journal and history index carry it, and a vision re-zero names the camera model it measured the legs by."""

import math

import numpy as np
import pytest

from host.session import machsel
from host.cal import calhist
from host.calrun import rezero
from host.link import calmodel
from host.cal.calstore import CalStore, origin_of
from host.calrun.rezero import TURN
from host.served.realsession import Session
from tests.calfixtures import seed_cal


def _session():
    return Session.open(machsel.parse("emu"), scale=0.25, emu={"plant": "crude", "seed": 3}, prepare=False)


def _index(path):
    return {r["reason"]: r for r in calhist._rows(CalStore(path).history_dir)}


def test_store_write_records_the_origin_it_is_given_or_its_actor(tmp_path):
    path = tmp_path / "cal.json"
    s = CalStore(path, fullsync=False)
    seed_cal(calmodel.Calib((1, 2, 3, 4, 5, 6), (1, -1, 1, -1, 1, -1), (0, 0, 0, 0, 0, 0), (0.0,) * 6), path)  # rev 1
    asked = origin_of("trim", verb="calrun.trim", who="alice", client="page #2")
    doc = s.update("host:trim", "asked", lambda d: d.update(zero=[0.1] * 6), origin=asked)
    assert doc["write"]["origin"] == asked
    assert _index(path)["asked"]["origin"] == asked
    doc = s.update("ident:geom", "job", lambda d: d.update(geomfit={"x": 1}))  # no origin given: the actor is the source
    assert doc["write"]["origin"] == origin_of("ident:geom")
    assert _index(path)["job"]["origin"]["source"] == "ident:geom"


def test_rezero_journal_and_index_carry_source_who_and_client(tmp_path, monkeypatch):
    path = tmp_path / "cal.json"
    monkeypatch.setenv("SP2_CALIBRATION", str(path))
    s = _session()
    try:
        s.clock.sleep(5.0)
        seed_cal(s.calib, path)
        q0 = s.machine.status().q.copy()
        truth = q0 + np.array([1, 0, 0, 0, 0, 0]) * TURN
        asked = origin_of("manual", verb="calrun.zero.apply", who="alice", client="page #2")
        rezero.rezero(s, truth, [0], origin=asked)
        rows = _index(path)
        for reason in ("begin rezero", "rezero legs [0]"):
            assert rows[reason]["origin"] == asked, reason
        assert "pending" not in CalStore(path).read()
    finally:
        s.close()


def test_rollback_keeps_who_asked_and_names_the_undo(tmp_path, monkeypatch):
    path = tmp_path / "cal.json"
    monkeypatch.setenv("SP2_CALIBRATION", str(path))
    s = _session()
    try:
        s.clock.sleep(5.0)
        seed_cal(s.calib, path)
        q0 = s.machine.status().q.copy()
        truth = q0 + np.array([1, 0, 0, 0, 0, 0]) * TURN
        real_plan = rezero.plan

        def wrong_zero(calib, q, want, legs):
            k, new = real_plan(calib, q, want, legs)
            return k, calmodel.Calib(new.legmap, new.sign, new.turns, tuple(z + math.radians(2.0) for z in new.zero))
        monkeypatch.setattr(rezero, "plan", wrong_zero)
        asked = origin_of("landing", verb="calrun.zero.apply", who="bob", client="page #3")
        with pytest.raises(ValueError, match="off after three tries"):
            rezero.rezero(s, truth, [0], origin=asked)
        abort = CalStore(path).read()["last_abort"]
        assert abort["origin"]["source"] == "landing" and abort["origin"]["who"] == "bob"
        assert abort["origin"]["verb"] == "rollback"
    finally:
        s.close()


def test_vision_names_the_camera_model_by_rev_and_digest(tmp_path, monkeypatch):
    from host.camera import visionzero
    path = tmp_path / "cal.json"
    monkeypatch.setenv("SP2_CALIBRATION", str(path))
    seed_cal(calmodel.Calib((1, 2, 3, 4, 5, 6), (1, -1, 1, -1, 1, -1), (0,) * 6, (0.0,) * 6), path)
    CalStore(path, fullsync=False).update("boardcal:lens", "lens", lambda d: d.update(lens={"f": 1.0}))
    m = visionzero.camera_model()
    assert m["rev"] == CalStore(path).read()["rev"] and len(m["key"]) == 16
    assert m == visionzero.camera_model()  # the same model, the same key
