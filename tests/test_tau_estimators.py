"""The camera's time offset τ the production estimator finds (host/camera/visiondelay.py: the crank angles the judge reads from each
frame, against the encoders) against the offset the sim camera injects (plant/sensor.py CameraSpec.latency). Heavy (a plant run): go
through the lane (`sh tools/lane.sh 4 uv run pytest tests/test_tau_estimators.py`)."""

import json
from types import SimpleNamespace

import numpy as np

from tests import geomdoc
from host.cal.geomjudge import GeomModel
from host.cal.visionlimits import TRUST_PX
from host.cal.stills import MIN_IDS
from host.camera import visiondelay as VD
from host.emu.markersensor import MarkerSensor
from hwc.motor.readhist import ReadHistory
from host.sense.board import VisionBoard
from host.sense.lens import Lens
from host.sense.marker import MARKS
from hwc.serve.machine.modes import Follow
from host.session.siminproc import assemble
from host.tapes.runlog import Recorder
from core.profile import smoothstep
from hw.ball import BENCH
from hw.camera import Camera
from hw.camera import CameraSpec
from plant.apart import Apart
from plant.plant import Plant
from space.scene import home_pose
from vision.plate import PLATE_TARGET

LAT = 0.025  # s: the sim camera's injected latency (exposure → host arrival)
STAMP_LAG = 0.5e-3  # s: a read's stamp after the drive's sample, at most (its reply's serve and CAN frame): τ is on the reads' clock
# Measured on seeds 3–7 (this sim run, LAT injected): the bias tau − LAT is −0.407…−0.356 ms. The window's lower edge is STAMP_LAG,
# the upper −0.28 ms.
ZERO = np.radians(
    [1.0, -1.0, 1.0, -1.0, 1.0, -1.0]
)  # a 1° encoder zero error on every leg: a constant the estimator must not see


def _excite(t: float) -> np.ndarray:
    """A pose (mm, deg) about home at s after the start: three incommensurate sines, faded in over 1 s (no jump)."""
    turn = [
        6 * np.sin(2 * np.pi * 2.3 * t),
        5 * np.sin(2 * np.pi * 1.7 * t + 0.7),
        4 * np.sin(2 * np.pi * 1.1 * t + 1.9),
    ]
    return smoothstep(t) * (home_pose() + np.array([0.0, 0.0, 0.0, *turn]))


def _shake(camera: CameraSpec, seed: int, seconds: float = 5.0):
    """The plate streamed through `_excite` with the marker camera watching: the run (host/tapes/runlog.py) it leaves."""
    plant = Plant(BENCH)
    sim = assemble(
        np.random.default_rng(0),
        plant=plant,
        usb=False,
        sensor=MarkerSensor(plant, MARKS, camera, seed),
        zero=ZERO,
        eager=True,
    )
    sim.runner.on_tick.append(Apart(plant).tick)  # two parts of the machine that meet end the run (plant/apart.py)
    t0 = plant.t
    sim.host.mode = Follow(_excite)
    rec = Recorder().attach(sim.host, sim.machine)
    sim.runner.advance(t0 + seconds)
    return rec.run(latency=camera.latency)


def _judge(rig) -> GeomModel:
    """The judge the production rows use (host/cal/geomjudge.py GeomModel, run by host/camera/visionwork.py), on the sim's board: the
    identification at nominal (the sim's own geometry, no error to find), the rig's camera. The doc is built as test_geomjudge builds its."""
    cam = Camera(rig)
    vb = VisionBoard(
        rig, PLATE_TARGET, Lens(np.array([[cam.f, 0, cam.cx], [0, cam.f, cam.cy], [0, 0, 1.0]]), np.zeros(5))
    )
    doc = json.loads(json.dumps(geomdoc.sections(vb, vb.zeros(), np.zeros(66), {"accepted": True}, np.zeros(6))))
    return GeomModel(doc, rig)


def _history(run) -> ReadHistory:
    """The run's encoder reads in production's history (hwc/motor/readhist.py), each leg's distinct reads at their host times (the sim's
    reads already carry the zero error): fed one leg's read at a time, as a status that has only that drive's stamp, so `.at` is
    ReadHistory.at and the read path the production rows use is the one under test."""
    hist = ReadHistory(6)
    nan = np.full(6, np.nan)
    for leg in range(6):
        for t, q in zip(*run.reads(leg), strict=True):
            t_s, q_s = nan.copy(), nan.copy()
            t_s[leg], q_s[leg] = t, q
            hist.feed(SimpleNamespace(t=t_s, q=q_s))
    return hist


def _rows(run, judge: GeomModel, read_at):
    """The production rows' crank angles: each frame judged at its arrival's encoder read, θ = read + the judge's error (rad) — the camera's
    crank at its exposure, whatever read it was judged against."""
    t_recv, theta = [], []
    for t, px in zip(run.frame_t, run.frame_px, strict=True):
        if px is None:
            continue
        ids = np.flatnonzero(np.isfinite(px).all(1))
        if len(ids) < MIN_IDS:
            continue
        q = read_at(np.array([t]))[0][0]
        if not np.isfinite(q).all():
            continue
        e, rms = judge.crank_error(q, ids, px[ids])
        if rms <= TRUST_PX:
            t_recv.append(t)
            theta.append(q + np.radians(e))
    return np.array(t_recv), np.array(theta).reshape(-1, 6)


def test_the_estimator_recovers_the_injected_offset(rig_json):
    run = _shake(CameraSpec(latency=LAT), seed=3)
    read_at = _history(run).at
    t_recv, theta = _rows(run, _judge(rig_json), read_at)
    prod = VD.estimate(t_recv, theta, read_at)
    print(f"tau: visiondelay {prod.tau - LAT:+.6f} s (sd {prod.sd:.2e}, {prod.n} rows)")
    assert prod.ok, prod.why
    assert -STAMP_LAG < prod.tau - LAT < -2.8e-4, prod.tau - LAT  # the injected offset, on the reads' clock
