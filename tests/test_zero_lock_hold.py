"""Calibration writers hold the runner's lock R only for their O(1) part (#230): the stills, the settle and read waits, the journal and the
store's file writes run outside R; the Stop check and the in-memory publish run under it. Every writer of the set is measured: the longest
single R hold of its run (must stay under 50 ms), and a tick that takes R every millisecond waits under 50 ms at p99 over 200 ticks while
the writer runs. Platform writers run on the emulator (the fixtures of tests/test_rezero.py); crank writers run on the engine stub."""

from __future__ import annotations

import math
import os
from dataclasses import replace
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from host.calrun import calcurrent, caltrim, calwrites, rezero
from host.calrun.slipguard import SlipGuard
from host.cal.calstore import CalStore
from host.camera import visionzero
from host.cal import calib
from host.served.realsession import Session
from host.session import machsel
from host.served.stopadmission import StopAdmission, TrimFreeze
from space.scene import home_pose
from tests.calfixtures import cal_file, write_cal_file  # noqa: F401 (cal_file: the fixture the crank test uses)
from tests.test_calwrites import Machine, engine
from tests.emufix import powered
from tests.livestub import live_stub

HOLD_MAX_S = (
    0.050  # one R hold of a writer, the tick's stall bound (docs/pitfalls.md: a tick stall over ~50 ms faults the G474)
)
TICKS = 200


class Suspensions:
    """The time this process did not run (a SIGSTOP, a memguard pause), from a heartbeat thread: it beats every 5 ms, and a gap over GAP s
    in which the process used almost no CPU (under IDLE of the gap) is a suspension. Its stop is not the writer's: a hold or a tick wait
    across one is charged only for the time the process ran. A gap the process spent computing (a C call holding the GIL inside R) is not
    a suspension: it stays charged to the writer."""

    GAP = 0.1
    IDLE = 0.2  # process CPU over wall time below this in a gap: stopped, not busy
    _singleton: "Suspensions | None" = None

    def __init__(self) -> None:
        self.gaps: list[tuple[float, float]] = []
        self._last, self._cpu = time.perf_counter(), time.process_time()
        threading.Thread(target=self._beat, daemon=True).start()

    def _beat(self) -> None:
        while True:
            now, cpu = time.perf_counter(), time.process_time()
            if now - self._last > self.GAP and cpu - self._cpu < self.IDLE * (now - self._last):
                self.gaps.append((self._last, now))
            self._last, self._cpu = now, cpu
            time.sleep(0.005)

    @classmethod
    def get(cls) -> "Suspensions":
        if cls._singleton is None:
            cls._singleton = cls()
        return cls._singleton

    def charged(self, t0: float, t1: float) -> float:
        """t1 - t0 less the part of it the process was suspended. A suspension that ends just before t1 may not be recorded yet (the
        heartbeat wakes after the writer that resumed): the open gap since the last beat counts too."""
        gaps = list(self.gaps)
        if t1 - self._last > self.GAP and time.process_time() - self._cpu < self.IDLE * (t1 - self._last):
            gaps.append((self._last, t1))
        return (t1 - t0) - sum(max(0.0, min(t1, b) - max(t0, a)) for a, b in gaps)


class Measured:
    """A lock that records the outermost hold of each thread (the probe of #230: acquire/release counted per thread)."""

    def __init__(self, inner):
        Suspensions.get()  # the heartbeat runs before the first hold, so a stall in it is seen
        self.inner = inner
        self.holds: list[float] = []
        self._tl = threading.local()
        self._mu = threading.Lock()

    def acquire(self, blocking=True, timeout=-1):
        ok = self.inner.acquire(blocking, timeout)
        if ok:
            d = getattr(self._tl, "d", 0)
            if d == 0:
                self._tl.t0 = time.perf_counter()
            self._tl.d = d + 1
        return ok

    def release(self):
        d = self._tl.d - 1
        self._tl.d = d
        if d == 0:
            with self._mu:
                self.holds.append(Suspensions.get().charged(self._tl.t0, time.perf_counter()))
        self.inner.release()

    def __enter__(self):
        self.acquire()
        return self

    def __exit__(self, *a):
        self.release()


def make_live(s) -> SimpleNamespace:
    live = live_stub(session=s, vision=None, crank=None)
    live.stops = StopAdmission(TrimFreeze(live), run=lambda m: None, answer=lambda *a: None, start=lambda f: None)
    return live


@pytest.fixture
def emu(tmp_path, monkeypatch):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path / "state"))
    write_cal_file(tmp_path, monkeypatch)
    s = Session.open(
        machsel.parse("emu"), scale=0.25, emu=powered({"plant": "crude", "seed": 3}), prepare=False, continuity=True
    )
    try:
        assert s.wait(("off", "stopped"), 30), s.status()
        s.clock.sleep(2.0)
        # the emulator takes its calibration from the emulator (no rev): the store file this session writes is the one the test seeded, and it
        # is made to hold the session's calibration (the two must agree, as in the field: a rollback writes the session's legs back)
        doc = CalStore(Path(os.environ["SP2_CALIBRATION"])).update(
            "host:save",
            "the emulator's calibration",
            lambda d: d.update(turns=list(s.calib.turns), zero=list(s.calib.zero)),
        )
        s.calib = replace(s.calib, rev=doc["rev"])
        yield s
    finally:
        caltrim.flush()
        s.close()


class FakeVC:
    """The vision thread's surface that visionzero's calibrate uses: two trusted stills with leg 0 off by `err` degrees; each still takes
    0.3 s, as a camera still does."""

    def __init__(self, live, err: float | list[float]):
        self.live, self.err = live, err
        self.slip = SlipGuard(live)  # (zerocheck.run's clear takes its lock)

    def stopping(self) -> bool:
        return False

    def step(self, step, k, n) -> None:
        pass

    def record(self, row) -> None:
        pass

    def one(self) -> dict:
        s = self.live.session
        time.sleep(0.3)
        read = np.degrees(s.machine.status().q).tolist()
        e = self.err if isinstance(self.err, list) else [self.err, 0.0, 0.0, 0.0, 0.0, 0.0]
        return {
            "ok": True,
            "trusted": True,
            "why": None,
            "rms_px": 0.1,
            "e_deg": e,
            "read_deg": read,
            "plate": home_pose().tolist(),  # (at home: the fractions are judged, host/camera/visionzero.py)
        }


def platform_zero(s, live):
    return calwrites.platform_zero(
        live, {"type": "calrun", "source": "landing", "legs": [0], "expect_rev": s.calib.rev, "keep_fraction": True}
    )


def vision_apply(s, live):
    out = visionzero.calibrate(FakeVC(live, 3.0), epoch=None)
    assert "re-zeroed legs [0]" in out["msg"], out
    return out


def test_vision_apply_writes_only_the_legs_past_the_camera_models_own_error(emu):
    """07:59 REAL (#878): a camera model a remount had made stale read legs 0–2 off by 0.7–2.0° beside a real slip of leg 5."""
    s = emu
    before = list(zip(s.calib.zero, s.calib.turns, strict=True))
    out = visionzero.calibrate(FakeVC(make_live(s), [-0.73, 2.03, -1.16, 0.39, 0.16, -45.28]), epoch=None)
    assert out["legs"] == [5], out
    assert "legs [0, 1, 2] read 0.6–2.5° off" in out["msg"], out
    assert [i for i, now in enumerate(zip(s.calib.zero, s.calib.turns, strict=True)) if now != before[i]] == [5], out


def platform_trim(s, live):
    return caltrim.trim(live, 2, 0.5, epoch=None)


def rezero_direct(s, live):
    before = s.machine.status().q + s.calib.zero_error
    return rezero.rezero(s, before, [1])


PLATFORM_WRITERS = {
    "platform_zero": platform_zero,
    "vision_apply": vision_apply,
    "platform_trim": platform_trim,
    "rezero_direct": rezero_direct,
}


@pytest.mark.parametrize("name", sorted(PLATFORM_WRITERS))
def test_platform_writer_holds_the_runner_lock_for_o1_only(emu, name):
    s = emu
    live = make_live(s)
    lock = Measured(s.runner.lock)
    s.runner.lock = lock
    waits: list[float] = []
    done = threading.Event()

    def tick() -> None:  # the 800 Hz tick's lock taking, one per period, for as long as the writer runs
        for _ in range(TICKS):
            t0 = time.perf_counter()
            with s.runner.lock:
                pass
            waits.append(Suspensions.get().charged(t0, time.perf_counter()))
            time.sleep(0.001)
        done.set()

    th = threading.Thread(target=tick, daemon=True)
    th.start()
    t0 = time.perf_counter()
    PLATFORM_WRITERS[name](s, live)
    wall = time.perf_counter() - t0
    th.join(timeout=30)
    s.runner.lock = lock.inner
    longest = max(lock.holds or [0.0])
    p99 = float(np.percentile(waits, 99)) if waits else math.inf
    print(
        f"\n{name}: wall {wall:.3f} s, longest R hold {longest * 1000:.1f} ms, tick wait p99 {p99 * 1000:.1f} ms, n={len(waits)}"
    )
    assert longest < HOLD_MAX_S, (
        f"{name} holds R for {longest * 1000:.0f} ms (the tick stalls over {HOLD_MAX_S * 1000:.0f} ms)"
    )
    assert p99 < HOLD_MAX_S, f"{name}: the tick waited {p99 * 1000:.0f} ms at p99 for R"


@pytest.mark.usefixtures("cal_file")
def test_crank_writers_hold_the_engine_lock_for_o1_only(tmp_path, monkeypatch):
    """The crank rig's writers (trim, current) on the engine stub: the engine's lock is the runner's R (rigengine). The store write is slowed
    to a disk stall (0.3 s, as the file lock's p99 under load: host/cal/calstore.py)."""
    from host.cal import calib as calibio

    real = calibio.store_write

    def slow(*a, **k):
        time.sleep(0.3)
        return real(*a, **k)

    monkeypatch.setattr(calibio, "store_write", slow)
    c = calib.load(Path(os.environ["SP2_CALIBRATION"]))
    holds = {}
    for name, run in (
        ("crank_trim", lambda e: calwrites.trim(e, 0, 2.0)),
        ("crank_current", lambda e: calcurrent.write(e.s, e.m, e.lock, [1000.0] * 6)),
    ):
        m = Machine(state="off" if name == "crank_current" else "on")
        e = engine(tmp_path, m, c)
        rec = Measured(e.lock)
        e.lock = e.s.runner.lock = rec
        run(e)
        holds[name] = max(rec.holds or [0.0])
    print("\ncrank R holds (ms):", {k: round(v * 1000, 1) for k, v in holds.items()})
    assert all(v < HOLD_MAX_S for v in holds.values()), holds


class _StalledKeeper:
    """The keeper's reference (the last-pose file) with a disk stall of its write (0.3 s, as the file lock's p99 under load)."""

    def __init__(self):
        self.seeds: list[int] = []

    def seed(self, calib, rev, proved=()) -> None:
        time.sleep(0.3)
        self.seeds.append(rev)


def test_rezero_seed_of_the_reference_holds_r_for_o1_only(emu):
    """#263: a re-zero's publish is O(1) under R; the reference's file write (the keeper's seed) runs after R is released."""
    s = emu
    keeper = s.keeper
    s.keeper = _StalledKeeper()
    lock = Measured(s.runner.lock)
    s.runner.lock = lock
    try:
        rezero_direct(s, make_live(s))
    finally:
        s.runner.lock = lock.inner
        seeded, s.keeper = s.keeper.seeds, keeper
    longest = max(lock.holds or [0.0])
    print(f"\nrezero seed: longest R hold {longest * 1000:.1f} ms, seeds={len(seeded)}")
    assert seeded, "the re-zero did not seed the reference"
    assert longest < HOLD_MAX_S, (
        f"the re-zero holds R for {longest * 1000:.0f} ms while the reference is written (the tick stalls over {HOLD_MAX_S * 1000:.0f} ms)"
    )


TRIM_DEG = 0.5  # a trim on leg 0, the leg the re-zero makes read its truth
PHASES = ("before", "stage", "publish")


def _cal_path() -> Path:
    return Path(os.environ["SP2_CALIBRATION"])


def _hook(monkeypatch, name: str, action) -> None:
    """Run `action()` on the first call of rezero's `name` (after the original), on the caller's thread, with no lock held: the phase."""
    orig = getattr(rezero, name)
    fired = []

    def wrapped(*a, **k):
        out = orig(*a, **k)
        if not fired:
            fired.append(True)
            action()
        return out

    monkeypatch.setattr(rezero, name, wrapped)


def _phase(monkeypatch, phase: str, action) -> None:
    if phase == "stage":
        _hook(monkeypatch, "still", action)  # the first still of the staged phase
    elif phase == "publish":
        _hook(monkeypatch, "read_after", action)  # after the machine's ORIGIN, before the commit and the publish


@pytest.mark.parametrize("phase", PHASES)
def test_operator_trim_landing_in_the_staged_phase_is_kept(emu, monkeypatch, phase):
    s = emu
    live = make_live(s)
    monkeypatch.setattr(
        caltrim, "post_job", lambda job: None
    )  # the trim stays unsaved (its save is the background thread's): an input the stage cannot see
    trims = []

    def trim() -> None:
        trims.append(caltrim.trim(live, 0, TRIM_DEG))

    if phase == "before":
        trim()  # landed before the stage
    else:
        _phase(monkeypatch, phase, trim)
    rev = s.calib.rev
    out = calwrites.zero_from_truth(
        s, [0], None, rev, False, "landing", 10.0, None, stops=live.stops, epoch=live.stops.epoch
    )
    assert trims, f"the trim did not land in phase {phase}"
    expected = out["zero"][0] - math.radians(
        TRIM_DEG
    )  # the zero the re-zero made, with the operator's increment on top (a trim is -deg on the zero)
    assert s.host.cal[0] == pytest.approx(expected, abs=1e-9), f"phase {phase}: the trim was lost or overwritten"


def test_stop_in_the_staged_phase_discards_before_any_write(emu, monkeypatch):
    s = emu
    live = make_live(s)
    before = _cal_path().read_bytes()
    held = getattr(
        s.machine, "hold_enable", None
    )  # (the emulator has no last-pose reference: its Enable hold is there before any Stop)
    msg = {"type": "power", "action": "stop"}

    def stop() -> None:
        live.stops.admit(id(msg), "stop", True, msg, frozenset())

    _hook(monkeypatch, "still", stop)  # the Stop comes during the first still: nothing has been journaled or moved
    with pytest.raises(ValueError):
        calwrites.zero_from_truth(
            s, [0], None, s.calib.rev, False, "landing", 10.0, None, stops=live.stops, epoch=live.stops.epoch
        )
    assert _cal_path().read_bytes() == before, "a discarded re-zero wrote the store"
    assert getattr(s.machine, "hold_enable", None) == held, "the discard set an Enable hold"


def test_stop_between_origin_and_publish_rolls_the_machine_and_the_file_back(emu, monkeypatch):
    s = emu
    live = make_live(s)
    before = CalStore(_cal_path()).read()  # the file as it was (the fixture's session and file agree)
    held = getattr(s.machine, "hold_enable", None)
    msg = {"type": "power", "action": "stop"}

    def stop() -> None:
        live.stops.admit(id(msg), "stop", True, msg, frozenset())

    _hook(monkeypatch, "read_after", stop)  # after ORIGIN (journaled, relabelled), before the publish
    with pytest.raises(ValueError):
        calwrites.zero_from_truth(
            s, [0], None, s.calib.rev, False, "landing", 10.0, None, stops=live.stops, epoch=live.stops.epoch
        )
    doc = CalStore(_cal_path()).read()
    assert tuple(doc["turns"]) == tuple(before["turns"]) and tuple(doc["zero"]) == pytest.approx(
        tuple(before["zero"])
    ), "the file kept the discarded re-zero"
    assert "pending" not in doc, "the journal was left open"
    assert tuple(s.calib.turns) == tuple(before["turns"]) and getattr(s.machine, "hold_enable", None) == held
