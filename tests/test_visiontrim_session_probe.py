"""A Follow estimate must never cross a served session replacement."""

import time
import threading
from contextlib import contextmanager

import numpy as np
import pytest

from host.cal import calib
from host.cal.calstore import CalStore
from host.calrun import calhandlers, caltrim
from host.camera import visioncal
from host.link.calmodel import IDENTITY
from host.session import powerverb
from tests.calfixtures import seed_cal
from tests.livestub import host_stub, live_stub, session_stub, stops_for


class ProbeVision(visioncal.VisionCal):
    def _ensure_stream(self):
        pass

    def _log(self, row):
        pass

    def emit(self, row):
        self._streamed(row)


def test_rows_from_old_session_cannot_write_new_session(tmp_path, monkeypatch):
    a_path, b_path = tmp_path / "a.json", tmp_path / "b.json"
    seed_cal(IDENTITY, a_path)
    seed_cal(IDENTITY, b_path)
    monkeypatch.setenv("SP2_CALIBRATION", str(b_path))
    a = session_stub(host=host_stub(cal=np.zeros(6)), calib=calib.load(a_path), calib_path=str(a_path))
    b = session_stub(host=host_stub(cal=np.zeros(6)), calib=calib.load(b_path), calib_path=str(b_path))
    live = live_stub(session=a)
    live.stops = stops_for(live)
    vc = ProbeVision(live, {}, store_path=str(a_path), log_dir=tmp_path, worker=object())
    live.vision = vc
    monkeypatch.setattr(calhandlers.calreads, "answer", lambda *args: None)
    monkeypatch.setattr(calhandlers, "issuer", lambda *args: ("operator", "page"))
    monkeypatch.setattr(visioncal, "verb", lambda *args: {})
    queued = []

    def save(job):
        queued.append(job[0])
        caltrim.save_snapshot(*job)

    monkeypatch.setattr(caltrim, "post_job", save)
    calhandlers.vision_follow(live, 1, {"on": True})
    base = {"t_exp": time.monotonic() + 1, "ok": True, "trusted": True, "rms_px": 0.1}
    before_a, before_b = CalStore(a_path).read(), CalStore(b_path).read()
    for _ in range(6):
        vc.record({**base, "e_deg": [3.0, 0, 0, 0, 0, 0]})  # Measure has no stream source
    assert len(vc.rows) == 6
    assert not queued and np.allclose(a.host.cal, 0)
    for _ in range(5):
        vc.emit({**base, "e_deg": [3.0, 0, 0, 0, 0, 0], "_source": a})
    assert not queued and np.allclose(a.host.cal, 0)
    live.session = b
    live.stops.bind(b)
    vc.emit({**base, "e_deg": [0.0] * 6, "_source": b})
    after_a, after_b = CalStore(a_path).read(), CalStore(b_path).read()
    observed = {
        "a_cal": a.host.cal.tolist(),
        "b_cal": b.host.cal.tolist(),
        "queued_b": sum(x is b for x in queued),
        "a_rev": (before_a["rev"], after_a["rev"]),
        "b_rev": (before_b["rev"], after_b["rev"]),
        "b_zero": after_b["zero"],
    }
    print("SESSION_BOUNDARY_PROBE", observed)
    assert np.allclose(b.host.cal, 0) and not queued and after_b == before_b and after_a == before_a, observed
    for _ in range(5):
        vc.emit({**base, "e_deg": [3.0, 0, 0, 0, 0, 0], "_source": b})
    assert queued == [b] and np.isclose(b.host.cal[0], np.radians(3))
    assert np.isclose(CalStore(b_path).read()["zero"][0], np.radians(3))


def test_session_swap_after_guard_cannot_apply_old_frame(tmp_path, monkeypatch):
    a_path, b_path = tmp_path / "a.json", tmp_path / "b.json"
    seed_cal(IDENTITY, a_path)
    seed_cal(IDENTITY, b_path)
    monkeypatch.setenv("SP2_CALIBRATION", str(b_path))
    a = session_stub(host=host_stub(cal=np.zeros(6)), calib=calib.load(a_path), calib_path=str(a_path))
    b = session_stub(host=host_stub(cal=np.zeros(6)), calib=calib.load(b_path), calib_path=str(b_path))
    live = live_stub(session=a)
    live.stops = stops_for(live)
    vc = ProbeVision(live, {}, store_path=str(a_path), log_dir=tmp_path, worker=object())
    live.vision = vc
    monkeypatch.setattr(calhandlers.calreads, "answer", lambda *args: None)
    monkeypatch.setattr(calhandlers, "issuer", lambda *args: ("operator", "page"))
    monkeypatch.setattr(visioncal, "verb", lambda *args: {})
    queued = []

    def save(job):
        queued.append(job[0])
        caltrim.save_snapshot(*job)

    monkeypatch.setattr(caltrim, "post_job", save)
    calhandlers.vision_follow(live, 1, {"on": True})
    base = {"t_exp": time.monotonic() + 1, "ok": True, "trusted": True, "rms_px": 0.1}
    before_a, before_b = CalStore(a_path).read(), CalStore(b_path).read()
    for _ in range(5):
        vc.emit({**base, "e_deg": [3.0, 0, 0, 0, 0, 0], "_source": a})
    assert not queued and np.allclose(a.host.cal, 0)
    original_guard = vc.guard

    def guard_and_swap(row):
        result = original_guard(row)
        live.session = b
        live.stops.bind(b)
        return result

    monkeypatch.setattr(vc, "guard", guard_and_swap)
    vc.emit({**base, "e_deg": [3.0, 0, 0, 0, 0, 0], "_source": a})
    after_a, after_b = CalStore(a_path).read(), CalStore(b_path).read()
    observed = {
        "a_cal": a.host.cal.tolist(),
        "b_cal": b.host.cal.tolist(),
        "queued_b": sum(x is b for x in queued),
        "a_rev": (before_a["rev"], after_a["rev"]),
        "b_rev": (before_b["rev"], after_b["rev"]),
        "b_zero": after_b["zero"],
    }
    print("SESSION_BOUNDARY_PROBE", observed)
    assert np.allclose(b.host.cal, 0) and not queued and after_b == before_b and after_a == before_a, observed


def test_queued_old_session_save_cannot_change_new_session_store(tmp_path, monkeypatch):
    path = tmp_path / "shared.json"
    seed_cal(IDENTITY, path)
    monkeypatch.setenv("SP2_CALIBRATION", str(path))
    a = session_stub(host=host_stub(cal=np.zeros(6)), calib=calib.load(path), calib_path=str(path))
    b = session_stub(host=host_stub(cal=np.zeros(6)), calib=calib.load(path), calib_path=str(path))
    live = live_stub(session=a)
    live.stops = stops_for(live)
    vc = ProbeVision(live, {}, store_path=str(path), log_dir=tmp_path, worker=object())
    live.vision = vc
    monkeypatch.setattr(calhandlers.calreads, "answer", lambda *args: None)
    monkeypatch.setattr(calhandlers, "issuer", lambda *args: ("operator", "page"))
    monkeypatch.setattr(visioncal, "verb", lambda *args: {})
    jobs = []
    monkeypatch.setattr(caltrim, "post_job", jobs.append)
    calhandlers.vision_follow(live, 1, {"on": True})
    row = {"t_exp": time.monotonic() + 1, "ok": True, "trusted": True, "rms_px": 0.1, "e_deg": [3.0, 0, 0, 0, 0, 0]}
    before = CalStore(path).read()
    history_before = sorted(p.name for p in CalStore(path).history_dir.glob("*"))
    for _ in range(6):
        vc.emit({**row, "_source": a})
    assert len(jobs) == 1 and jobs[0][0] is a and np.isclose(a.host.cal[0], np.radians(3))
    live.session = b
    live.stops.bind(b)
    with pytest.raises(ValueError, match="source session"):
        caltrim.save_snapshot(*jobs[0])
    after = CalStore(path).read()
    observed = {
        "a_cal": a.host.cal.tolist(),
        "b_cal": b.host.cal.tolist(),
        "rev": (before["rev"], after["rev"]),
        "file_zero": after["zero"],
    }
    print("DEFERRED_OLD_SESSION_SAVE", observed)
    assert np.allclose(b.host.cal, 0) and after == before, observed
    assert sorted(p.name for p in CalStore(path).history_dir.glob("*")) == history_before
    caltrim.trim(live, 0, -1.0, source=b)
    caltrim.save_snapshot(*jobs[-1])
    assert np.isclose(CalStore(path).read()["zero"][0], np.radians(1))


def test_stop_does_not_wait_for_calibration_publication(tmp_path, monkeypatch):
    path = tmp_path / "shared.json"
    seed_cal(IDENTITY, path)
    monkeypatch.setenv("SP2_CALIBRATION", str(path))
    a = session_stub(host=host_stub(cal=np.zeros(6)), calib=calib.load(path))
    live = live_stub(session=a)
    stopped = threading.Event()
    a.drive_power = lambda action, leg=None: stopped.set() if action == "stop" else None
    live.hold_locked = lambda *args, **kwargs: None
    live.hold_after = lambda *args, **kwargs: None
    live.stops = stops_for(live, run=lambda msg: powerverb.power(live, msg))
    jobs = []
    monkeypatch.setattr(caltrim, "post_job", jobs.append)
    caltrim.trim(live, 0, -1.0, source=a)
    entered, release = threading.Event(), threading.Event()

    class BlockingStore(CalStore):
        def update(self, *args, publication=None, **kwargs):
            assert publication is not None

            @contextmanager
            def blocked():
                with publication():
                    entered.set()
                    assert release.wait(5)
                    yield

            return super().update(*args, publication=blocked, **kwargs)

    monkeypatch.setattr(caltrim, "CalStore", BlockingStore)
    worker = threading.Thread(target=caltrim.save_snapshot, args=jobs[0])
    worker.start()
    switched = threading.Event()
    next_session = session_stub(host=host_stub(cal=np.zeros(6)))

    def switch():
        live.session = next_session
        switched.set()

    switcher = threading.Thread(target=switch)
    try:
        assert entered.wait(5)
        switcher.start()
        assert not switched.wait(0.1), "session switched during an earlier publication"
        assert live.stops.admit(1, "power.stop", True, {"type": "power", "action": "stop"}, frozenset()) is None
        stop = threading.Thread(target=live.stops.run_stop, args=({"type": "power", "action": "stop"},))
        stop.start()
        assert stopped.wait(1), "Stop waited for calibration publication"
        stop.join(1)
    finally:
        release.set()
        worker.join(5)
        switcher.join(5)
    assert not worker.is_alive()
    assert switched.is_set()
    assert np.isclose(calib.load(path).zero[0], np.radians(1))
