"""One session recording follows another with nothing lost between (host/served/realsessionrec.py `handover`, #1959, #1993). The daemon's ticks, the ESP's
lines and the camera's detections reach the hub on threads of their own, which do not wait for the runner's lock the hand-over holds. Here one of each comes
at the moment the next recording attaches, after the one before it is off the host and before the next one has its taps: where attach reads the
calibration."""

from types import SimpleNamespace
from typing import Any, cast

import numpy as np
import pytest

from host.machine import espaux
from host.machine.espaux import Heard
from host.rtclient.protocol import TapeSample
from host.served import realrecord, realsessionrec, recimu
from host.served.rtrun import RtRunner
from host.session import machsel
from host.tapes import tape
from tests.livestub import host_stub, live_stub, session_stub
from tests.machinestub import MachineStub
from tests.manualclock import ManualClock

RATE = 800.0


class _Machine(MachineStub):
    """Every tape tick has a host time (its link time), and there is an ESP on the link."""

    def __init__(self, heard: Heard) -> None:
        super().__init__()
        self.link = SimpleNamespace(on_aux=heard)

    def timed(self, samples: list[TapeSample]) -> list[tuple[float, TapeSample]]:
        return [(s.link_s, s) for s in samples]


class _Log:
    """The session's event log: each line to its observer, as the log gives it."""

    def __init__(self) -> None:
        self.observer: Any = None

    def add(self, kind: str, **k: Any) -> None:
        if self.observer is not None:
            self.observer({"t": 0.0, "kind": kind, **k})


class _Meter:
    def reset(self, *a: Any) -> None:
        pass

    def local(self, *a: Any) -> float:
        return float("nan")

    def heard(self, *a: Any, **k: Any) -> None:
        pass


class _Hub:
    """The served machine under recording. `come` is one arrival on each of the three streams, numbered; `meanwhile` is what happens
    while a recording attaches."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
        monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
        monkeypatch.setattr(espaux, "send", lambda link, text, wait=0.0: {"lines": []})
        monkeypatch.setattr(recimu, "begin", lambda machine: None)
        self.meanwhile: Any = lambda: None
        monkeypatch.setattr(tape, "calibration_identity", self._calibration)
        self.saved: list[tuple[Any, str]] = []
        monkeypatch.setattr(
            realsessionrec.runfiles, "save_soon", lambda live, rec, ended: self.saved.append((rec, ended))
        )
        self.n = 0
        self.heard, self.log = Heard(_Meter()), _Log()
        self.camera = SimpleNamespace(tap=None, tau=0.03, tau_sd=float("nan"))
        host, machine = host_stub(), _Machine(self.heard)
        self.runner = RtRunner(host, cast(Any, machine), ManualClock(), rate=RATE)
        session = session_stub(machine=machine, host=host, runner=self.runner, log=self.log, ball=None)
        self.live = live_stub(
            session=session,
            spec=machsel.parse("real:/dev/x"),
            vision=SimpleNamespace(stream=self.camera),
            _out=self._told,
        )

    def _told(self, msg: Any) -> None:
        raise AssertionError(msg)

    def _calibration(self) -> dict[str, str]:
        self.meanwhile()
        return {"calibration_sha": "cafe"}

    def come(self) -> None:
        self.n = n = self.n + 1
        t, zero = n / RATE, (0.0,) * 6
        self.runner.on_tape([TapeSample(t, zero, zero, n, 0, 0x3F, zero, t, (float(n),) * 6)])
        self.heard(t, SimpleNamespace(seq=n, text=f"imu {n} 0 16384 0 0 0 2345 {n}"), 0)
        if self.camera.tap is not None:
            self.camera.tap({"ids": [], "px": [], "mono": t, "t_exp": t, "pose": None})

    def roll(self) -> Any:
        realsessionrec.roll_auto(self.live, self.live.recs.session_rec)
        rec = self.live.recs.session_rec
        rec.motion.see(0.0, np.zeros(6), "on")
        rec.motion.see(0.1, np.full(6, 1.0), "on")  # (it moved: a stretch without motion is not saved)
        return rec


@pytest.fixture
def hub(monkeypatch, tmp_path):
    return _Hub(monkeypatch, tmp_path)


def _held(rec: Any) -> dict[str, list[float]]:
    """The numbers of the arrivals `rec` holds, by stream (a frame's by its arrival time)."""
    run = rec.run()
    return {
        "ticks": [round(t * RATE) for t in run.tick_t],
        "aux": [seq for _, seq, _ in rec.aux],
        "camera": [round(t * RATE) for t in run.frame_t],
    }


def test_what_comes_while_the_next_recording_attaches_is_on_one_of_the_two(hub):
    first = hub.roll()
    hub.come()
    hub.meanwhile = hub.come
    second = hub.roll()
    hub.come()
    realsessionrec.start(hub.live, "s1", None)  # (a recording asked for: the automatic one gives it the tap)
    third = hub.live.recs.session_rec
    hub.come()
    assert realsessionrec.finish(hub.live, "ended")
    hub.come()  # (after the last: on none)
    assert [(rec.name, ended) for rec, ended in hub.saved] == [
        (first.name, "limit"),
        (second.name, "yielded"),
        ("s1", "ended"),
    ]
    held = [_held(rec) for rec in (first, second, third)]
    for stream in ("ticks", "aux", "camera"):
        assert [n for h in held for n in h[stream]] == [1, 2, 3, 4, 5], (stream, held)
    assert [rec.meta["loop"]["ticks"] for rec in (first, second, third)] == [len(h["ticks"]) for h in held]
    assert hub.runner.sent_log is None and hub.heard.tap is None and hub.camera.tap is None


def test_a_recording_whose_follower_does_not_attach_is_saved_and_leaves_no_tap(hub):
    first = hub.roll()
    hub.come()

    def fails() -> None:
        hub.come()
        raise OSError("the calibration is not readable")

    hub.meanwhile = fails
    with pytest.raises(OSError, match="not readable"):
        hub.roll()
    hub.come()
    assert [(rec.name, ended) for rec, ended in hub.saved] == [(first.name, "limit")]
    assert _held(first) == {"ticks": [1, 2], "aux": [1, 2], "camera": [1, 2]} and first.meta["loop"]["ticks"] == 2
    assert hub.runner.sent_log is None and hub.heard.tap is None and hub.camera.tap is None
    assert hub.live.recs.session_rec is None


@pytest.mark.parametrize("auto", [True, False])
def test_a_session_tape_begins_at_its_start_line(hub, auto):
    """#1993: a line another thread logs while the recording attaches (REAL: `health`) is not the tape's first."""

    def health() -> None:
        hub.log.add("health", why="another thread's")

    attach = realrecord.ServedRecording.attach

    def attached(rec: Any, *a: Any, **k: Any) -> None:
        attach(rec, *a, **k)
        health()

    with pytest.MonkeyPatch.context() as m:
        m.setattr(realrecord.ServedRecording, "attach", attached)
        rec = hub.roll() if auto else None
        if rec is None:
            realsessionrec.start(hub.live, "s1", None)
            rec = hub.live.recs.session_rec
    health()
    assert [e["kind"] for e in rec.events] == ["rec_start", "health"]
