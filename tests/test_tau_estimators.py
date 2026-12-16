"""The camera's time offset τ by both estimators on the same simulated run, against the offset the sim camera injects (plant/sensor.py
CameraSpec.latency): ident/latency.py (the marker pixels through FK and the camera model) and host/camera/visiondelay.py (the crank angles
the production judge reads from each frame, against the encoders). Each checks the other: both recover the injected latency, and they agree
within TOL. Heavy (a plant run): go through the lane (`sh tools/lane.sh 4 uv run pytest tests/test_tau_estimators.py`)."""

import json
from types import SimpleNamespace

import numpy as np

from host.cal import geomstore as GS
from host.cal.geomjudge import GeomModel
from host.cal.visionlimits import TRUST_PX
from host.cal.stills import MIN_IDS
from host.camera import visiondelay as VD
from host.link.readhist import ReadHistory
from host.sense.board import VisionBoard
from host.sense.lens import Lens
from ident import latency, sim
from kin.crank import CrankIK
from hw.camera import Camera
from hw.camera import CameraSpec
from vision.plate import PLATE_TARGET

LAT = 0.025  # s: the sim camera's injected latency (exposure → host arrival)
STAMP_LAG = 0.5e-3  # s: a read's stamp after the drive's sample, at most (tests/test_ident_sim.py): both estimators are on the reads' clock
# Measured on seeds 3–7 (this sim run, LAT injected): the bias tau − LAT is −0.428…−0.356 ms (ident −0.428…−0.412, visiondelay
# −0.407…−0.356; the spread over all ten estimates is 0.072 ms). The window is that spread widened by itself on each side: the lower
# edge is STAMP_LAG, the upper −0.28 ms. The two estimators agree within 0.019–0.063 ms (the largest on seed 5).
TOL = 0.1e-3  # s: the two agree within this (worst measured 0.063 ms over the 5 seeds: 1.6× it)
ZERO = np.radians(
    [1.0, -1.0, 1.0, -1.0, 1.0, -1.0]
)  # a 1° encoder zero error on every leg: a constant the estimators must not see


def _judge(rig) -> GeomModel:
    """The judge the production rows use (host/cal/geomjudge.py GeomModel, run by host/camera/visionwork.py), on the sim's board: the
    identification at nominal (the sim's own geometry, no error to find), the rig's camera. The doc is built as test_geomjudge builds its."""
    cam = Camera(rig)
    vb = VisionBoard(
        rig, PLATE_TARGET, Lens(np.array([[cam.f, 0, cam.cx], [0, cam.f, cam.cy], [0, 0, 1.0]]), np.zeros(5))
    )
    doc = json.loads(json.dumps(GS.sections(vb, vb.zeros(), np.zeros(66), {"accepted": True}, np.zeros(6))))
    return GeomModel(doc, rig)


def _history(run) -> ReadHistory:
    """The run's encoder reads in production's history (host/link/readhist.py), each leg's distinct reads at their host times (the sim's
    reads already carry the zero error): fed one leg's read at a time, as a status that has only that drive's stamp, so `.at` is
    ReadHistory.at and the read path the production rows use is the one under test."""
    hist = ReadHistory()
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


def estimates(rig, seed: int):
    """Both estimators' τ on one seeded sim run (ident's Lag as a dict, visiondelay's Lag)."""
    w = sim.World(zero=ZERO, camera=CameraSpec(latency=LAT), seed=seed)
    run, marks, cam = sim.shake(w, 5.0)
    ident = latency.estimate(run, CrankIK(rig), cam, marks)
    read_at = _history(run).at
    t_recv, theta = _rows(run, _judge(rig), read_at)
    return ident, VD.estimate(t_recv, theta, read_at)


def test_both_tau_estimators_recover_the_injected_offset_and_agree(rig_json):
    ident, prod = estimates(rig_json, seed=3)
    print(
        f"tau: ident {ident['tau'] - LAT:+.6f} s (sd {ident['sd']:.2e}); visiondelay {prod.tau - LAT:+.6f} s (sd {prod.sd:.2e}, {prod.n} rows); agree {abs(prod.tau - ident['tau']) * 1e3:.3f} ms"
    )
    assert prod.ok, prod.why
    for tau in (
        ident["tau"],
        prod.tau,
    ):  # the injected offset, on the reads' clock (the stamp lag of tests/test_ident_sim.py)
        assert -STAMP_LAG < tau - LAT < -2.8e-4, tau - LAT
    assert abs(prod.tau - ident["tau"]) < TOL, (prod.tau, ident["tau"])
