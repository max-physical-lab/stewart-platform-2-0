"""The bench oscillator's test doubles (tests/test_bench_oscillation.py): a fake drive, the G474's board-timed stream as the host sees it,
a recording, and the jog Rig that wires them to a real Oscillation."""
import threading
import time

from bench.jog import Rig as BenchRig
from bench.lab_state import LabState
from bench.oscillation import Oscillation


class Drive:
    def __init__(self, feedback=True):
        self.feedback = feedback
        self.enabled_feedback = True
        self.targets = []

    def enabled(self):
        return 1

    def frame(self, *payload):
        return bytes(payload)

    def pos(self):
        return 0

    def query(self, code, **_kwargs):
        if code == 0x3A:
            return b'\x3a' + bytes([int(self.enabled_feedback), 0])
        if not self.feedback:
            return None
        return b'\x31' + bytes(7) if code == 0x31 else b'\x32\x00\x10\x00'

    def f5(self, pos, rpm, acc):
        self.targets.append((time.monotonic(), pos, rpm, acc))

    def sample(self, code, _cancelled):
        raw = self.query(code)
        return None if raw is None else (time.monotonic_ns() // 1000, raw)

    def try_f5(self, pos, rpm, acc):
        self.f5(pos, rpm, acc)
        return True


class Bridge:
    """The G474's board-timed stream as the host sees it: what was armed, pushed and stopped; 0x31 polls answer from a fake drive."""

    error = None

    def __init__(self, feedback=True):
        self.feedback = feedback
        self.polls = []
        self.n = 0
        self.armed = None
        self.pushed: list[int] = []
        self.ended = self.went = self.stopped = False

    def frame_seq(self):
        return self.n

    def bus_states(self, timeout=0.3):
        return ["S RUNNING 0 0 0 0 0 0 b1"]

    def recent_frames(self, n=64):
        return []

    def frames_since(self, seq, cid, code, timeout=0.02):
        time.sleep(0.01)
        if not self.feedback:
            return [], seq
        self.n = seq + 1
        return [(time.monotonic_ns() // 1000, b"\x31" + bytes(6) + b"\x34")], self.n

    def poll(self, cid, data, period_us, n):
        self.polls.append((period_us, n))

    def poll_stop(self, cid, data):
        pass

    def stream_arm(self, cid, period_us, speed):
        self.armed = (cid, period_us, speed)

    def stream_push(self, axes):
        self.pushed += axes
        return 1000, len(axes)

    def stream_end(self):
        self.ended = True

    def stream_go(self):
        self.went = True
        return 12345

    def stream_stats(self):
        return {"running": not self.stopped, "tripped": False, "finished": self.stopped, "n": len(self.pushed), "underruns": 0,
                "lat_std_us": 0.3, "lat_max_us": 20, "interval_dev_rms_us": 0.4, "wire": {}}

    def stream_stop(self):
        self.stopped = True
        return self.stream_stats()


class FakeRecording:
    id = "fake"
    error = ""

    def __init__(self, config):
        self.meta = {"config": config}
        self.events = []

    def emit(self, event):
        self.events.append(event)
        return True


class Rig:
    def __init__(self, feedback=True):
        self.lock = threading.Lock()
        self.lab = LabState()
        self.drive = Drive(feedback)
        self.br = Bridge(feedback)
        self.read_hz = 400.0
        self.servos = {3: self.drive}
        self.synced, self.off = {3: True}, {3: 0}
        self.state = {3: {}}
        self.ratio = 16
        self.command_hz = 25.0
        self.brakes = 0
        self.osc = Oscillation(self)

    def deg(self, axis):
        return axis / 1000

    def axis(self, deg):
        return round(deg * 1000)

    def brake(self, _drive):
        self.brakes += 1

    set_command_hz = BenchRig.set_command_hz
    stop_all = BenchRig.stop_all

    def say(self, _message):
        pass

    def begin_record(self, config):
        return FakeRecording(config)

    def finish_record(self, _rec, _status):
        pass

    def snapshot(self):
        return {"command_hz": self.command_hz, "osc": self.osc.snapshot()}


def wait_stopped(osc):
    deadline = time.monotonic() + 3
    while osc.active and time.monotonic() < deadline:
        time.sleep(0.01)
    assert not osc.active
