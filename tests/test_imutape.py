"""#423: a tape's plate IMU is one reader's for a SIM and a REAL tape (host/tapes/imutape.py).

The SIM tape's lines are the emulated ESP's (host/emu/espwire.py), tapped by a recording through the link's Heard as the real hub's are. The REAL
tape is an existing tape (a header, its ticks) with the synthetic plate IMU of host/emu/imusim.py laid in as its aux events, at the ranges the
run began in and after a range change. Both go back through imutape.read; each sample is the line's parse at the ranges in force."""

from types import SimpleNamespace
from typing import Any, cast

import numpy as np

from host.emu import espwire as E
from host.emu import imusim as S
from host.machine import espaux
from host.machine.espaux import Heard
from host.served import realrecord
from host.sense import imumount as IM
from host.tapes import imutape, tape
from host.tapes.runlog import Health, RunLog
from host.tapes.tapeout import SCRIPT_CHANNELS, write_run
from tests.livestub import host_stub


class _Meter:
    def reset(self, *a):
        pass

    def local(self, *a):
        return float("nan")

    def heard(self, *a, **k):
        pass


def _line(seq: int, text: str):
    return SimpleNamespace(seq=seq, text=text)


def _write(path, machine: str, meta: dict, events: list[dict], secs: float = 2.0):
    """An existing script tape: a header, `secs` of ticks at 200 Hz, no frames, and the given events (aux lines)."""
    t = 10.0 + np.arange(int(secs * 200)) / 200
    z = np.zeros((len(t), 6))
    run = RunLog(t, z, z, z + t[:, None], np.zeros(len(t)), z, np.zeros(0), [], health=Health.absent())
    hdr = tape.header(
        "script",
        channels=SCRIPT_CHANNELS,
        machine=machine,
        scale=None,
        hz=200.0,
        fw=None,
        cfg=None,
        calibration_sha="cafe",
        name="imu",
        label="imu",
        meta=meta,
    )
    return write_run(path, hdr, run, trim=None, loop=None, ended="done", events=events)


def _aux(t: float, seq: int, text: str) -> dict:
    return {"t": t, "kind": "aux", "seq": seq, "text": text}


def test_a_sim_tape_carries_the_emulated_esps_imu_and_reads_back_at_the_ranges_in_force(monkeypatch, tmp_path):
    """A recording on the simulated machine taps the emulated ESP's lines (samples at rest on gravity, its beats between them), a range change
    in the middle; the tape keeps the samples and the answer, and imutape reads each at the range in force: at rest 1 g both before and after."""
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    monkeypatch.setattr(tape, "calibration_identity", lambda: {"calibration_sha": "cafe"})
    pose = np.zeros(6)  # a plate at rest (mm, deg): the specific force is gravity alone
    p = SimpleNamespace(t=0.0, plant=SimpleNamespace(pose=lambda: pose))
    board = SimpleNamespace(world=SimpleNamespace(p=p))
    wire = E.EspWire(
        board, axes=np.eye(3), lever=np.array([10.0, 0.0, 5.0]), bias_rad_s=np.zeros(3)
    )  # (the rest assertion below is the ideal gyro's; the fitted bias is not what it tests)
    wire.rate_line(200)
    # (the recording starts the ESP's stream: tests/test_imu_stream.py tests that)
    monkeypatch.setattr(espaux, "send", lambda link, text, wait=0.0: {"lines": []})
    heard = Heard(_Meter())
    machine = SimpleNamespace(
        msg=None,
        link=SimpleNamespace(on_aux=heard, clock=SimpleNamespace(now=lambda: 0.0)),
        has_firmware=False,
        health=lambda: [],
    )
    rec = realrecord.ServedRecording("sim-imu", "sim", {"kind": "script", "machine": "emu"})
    rec.attach(host_stub(), cast(Any, machine))
    seq, secs = 0, 2.0
    for k in range(int(secs * 200)):
        t = k / 200
        p.t = t
        if (
            k == 200
        ):  # a range change one second in (the emulated sensor's own answer, then its counts at the new ranges)
            seq += 1
            heard(t, _line(seq, wire.cfg_line(1, 1, 3)), 0)
        if k % 4 == 0:
            seq += 1
            heard(t, _line(seq, f"ESP,{seq},{int(t * 1000)}"), 0)
        seq += 1
        heard(t, _line(seq, wire.sample(t)), 0)
    rec.detach()
    path = tmp_path / "sim-imu.tape.mcap"
    events = [*rec.events, *({"t": t, "kind": "aux", "seq": q, "text": x} for t, q, x in rec.aux)]
    _write(path, "emu", {"kind": "script", "machine": "emu"}, events, secs)

    aux = [e for e in tape.read(str(path)).events if e.get("type") == "aux"]
    assert not any(e["text"].startswith("ESP,") for e in aux)  # (the beats are not kept)
    assert sum(e["text"].startswith("imu ") for e in aux) == int(secs * 200)
    imu = imutape.read(path)
    assert imu.simulated and len(imu) == int(secs * 200)
    before, after = slice(0, 150), slice(250, None)  # (away from the change: 1 s in, a sample's own time)
    g = np.array([0.0, 0.0, 1.0])
    assert np.abs(imu.f[before] - g).max() < 0.01  # RESET: ±2 g
    assert (
        np.abs(imu.f[after] - g).max() < 0.01
    )  # ±4 g after `imu cfg 1 1 3`: the counts doubled per g, read at the new range
    assert np.abs(imu.w).max() < 0.01  # a plate at rest: no body rate beyond the noise


def test_a_real_tape_from_an_existing_tape_plus_synthetic_imu_round_trips(monkeypatch, tmp_path):
    """An existing REAL tape gets the synthetic plate IMU (host/emu/imusim.py record) as aux lines, its ranges begun at ±4 g / ±500 dps (meta.imu_cfg)
    and changed to ±2 g / ±250 dps half-way (an `ok imu` answer). The samples written as text, read back, are the counts the record made:
    exact to the count, and within one count of the record's own values."""
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    truth = S.Truth(A=np.eye(3), r=np.array([10.0, 0.0, 5.0]))
    rec = S.record(truth, secs=2.0, seed=3, imu_dt=0.005)  # the ESP streams at 200 Hz (IMU_RATE_MAX)
    f_all, w_all, stamp, arrive = rec["f"], rec["w"], rec["stamp"], rec["arrive"]
    n = len(arrive)
    mid = n // 2
    cfg_a, cfg_b = IM.Range(1, 1, 0), IM.Range(0, 0, 0)  # ±4 g / ±500 dps, then ±2 g / ±250 dps
    lines = []
    seq = 100
    for k in range(n):
        if k == mid:
            seq += 1
            lines.append(_aux(arrive[k] - 1e-3, seq, "ok imu accel=2g gyro=250dps dlpf=0"))
        cfg = cfg_a if k < mid else cfg_b
        a = np.rint(f_all[k] / cfg.g_per_count).astype(int)
        g = np.rint(w_all[k] / cfg.rad_per_count).astype(int)
        seq += 1
        text = f"imu {a[0]} {a[1]} {a[2]} {g[0]} {g[1]} {g[2]} 2345 {round(stamp[k] * 1e5):07d}"
        lines.append(_aux(float(arrive[k]), seq, text))
    path = tmp_path / "real-imu.tape.mcap"
    meta = {"kind": "script", "machine": "real:/dev/x", "imu_cfg": "ok imu accel=4g gyro=500dps dlpf=0"}
    _write(path, "real:/dev/x", meta, lines, secs=2.0)

    imu = imutape.read(path)
    assert not imu.simulated and len(imu) == n
    assert np.array_equal(imu.seq, np.array([x["seq"] for x in lines if x["text"].startswith("imu ")]))
    assert np.allclose(imu.t, arrive) and np.allclose(imu.stamp, np.round(stamp * 1e5) * 1e-5, atol=1e-9)
    gpc = np.array([cfg_a.g_per_count] * mid + [cfg_b.g_per_count] * (n - mid))[:, None]
    rpc = np.array([cfg_a.rad_per_count] * mid + [cfg_b.rad_per_count] * (n - mid))[:, None]
    assert np.allclose(
        imu.f, np.rint(f_all / gpc) * gpc, atol=1e-12
    )  # the text is the counts the record made, read at the range in force
    assert np.allclose(imu.w, np.rint(w_all / rpc) * rpc, atol=1e-12)
    assert np.abs(imu.f - f_all).max() <= gpc.max()  # (one count of 4 g: the text's own rounding)
    assert np.abs(imu.w - w_all).max() <= rpc.max()


def test_a_real_tape_with_no_range_answer_is_marked_assumed_and_takes_the_given_range(monkeypatch, tmp_path):
    """#490: tapes with no range answer (the 12-07/12-11 sweeps, the 12-12 ball runs; `ok imu rate=200` is not one). Their ranges are inferred
    from gravity and said (`assumed`); a given `cfg` or the tape's own answer wins, and the emulated ESP's default is its truth. The lines are the
    12-12 ball run s2-1212-h's own: at the reset ranges they read 0.5 g."""
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    real = (
        "8482 16 1312 298 87 -56",
        "8160 1768 1806 163 -500 -883",
        "8358 287 1124 373 -19 5",
        "7526 -1060 1288 329 665 -1509",
    )

    def lines(counts) -> list[dict]:
        return [_aux(10.0 + 0.005 * k, 100 + k, f"imu {counts[k % len(counts)]} 3387 2802793") for k in range(60)]

    wide_tape = lines(real)  # a sensor at 4 g: 8192 counts are 1 g
    reset_tape = lines(("16384 0 0 400 0 0",))  # a sensor at its reset ranges: 16384 counts are 1 g

    def read(machine: str, meta: dict, cfg=None, lines=wide_tape, n=[0]):  # noqa: B006 (a counter for the file names)
        n[0] += 1
        path = tmp_path / f"{machine.split(':')[0]}-{n[0]}.tape.mcap"
        _write(path, machine, {"kind": "script", "machine": machine, **meta}, lines, secs=1.0)
        return imutape.read(path, cfg)

    wide = IM.Range(1, 1, 3)  # 4 g / 500 dps, the sweeps' range
    guess = read("real:/dev/x", {"imu_cfg": "ok imu rate=200"})
    given = read("real:/dev/x", {"imu_cfg": "ok imu rate=200"}, wide)
    own = read("real:/dev/x", {"imu_cfg": "ok imu accel=4g gyro=500dps dlpf=3"}, IM.RESET)
    emu = read("emu:esp", {})
    forced = read("real:/dev/x", {}, IM.RESET)
    assert guess.assumed and not given.assumed and not own.assumed and not emu.assumed and not forced.assumed
    assert np.allclose(guess.f, given.f) and np.allclose(guess.w, given.w) and np.allclose(own.f, given.f)
    assert 0.95 < np.median(np.linalg.norm(guess.f, axis=1)) < 1.1
    assert np.allclose(given.f, 2 * forced.f) and np.allclose(
        emu.f, forced.f
    )  # (the emulated ESP starts at the reset ranges)
    still = read("real:/dev/x", {}, lines=reset_tape)
    assert still.assumed and np.allclose(np.linalg.norm(still.f, axis=1), 1.0)
    # samples ahead of the first answer are inferred, those after it read at it
    later = [*reset_tape[:5], _aux(10.03, 200, "ok imu accel=4g gyro=500dps dlpf=3"), *wide_tape[6:]]
    both = read("real:/dev/x", {}, lines=later)
    assert (
        both.assumed
        and np.allclose(np.linalg.norm(both.f[:5], axis=1), 1.0)
        and 0.9 < np.linalg.norm(both.f[-1]) < 1.15
    )
