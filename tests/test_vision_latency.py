"""H7's measurement (ident/camlatency.py): the flash estimator against flashes drawn with a known latency, the verdicts, and the
gate that stops at 30 ms. The wall-paced end to end (a software LED and camera) is `python -m ident.camlatency flash --selftest`."""

import json
import threading
import time
from http.server import ThreadingHTTPServer

import cv2
import numpy as np
import pytest

from core import paths
from ident import camlatency as latency
from vision import camd_core as camd
from vision.camd_http import make_handler
from vision.fakes import DARK, LIT, FlashRig, LedSource
from vision.target import Target

TF = 1 / 120


def draw(tau, n=60, jitter=0.001, exposure=0.002, seed=0, driver=True, outlier=0.0):
    """Flashes at random times and the frames a camera at 120 fps (random phase) shows of them, the frame `tau` after its
    exposure's middle: (t_on, ready, stamp, level)."""
    rng = np.random.default_rng(seed)
    rig = FlashRig()
    t_on = np.cumsum(rng.uniform(0.45, 0.85, n)) + 1.0
    for t in t_on:
        rig.edges += [(t, True), (t + 0.25, False)]
    mid = np.arange(0.5, t_on[-1] + 1.0, TF) + rng.uniform(0, TF)
    ready = mid + tau + rng.normal(0, jitter, len(mid))
    if outlier:
        ready = ready + (rng.random(len(mid)) < outlier) * rng.uniform(
            0.05, 0.2, len(mid)
        )  # a stalled thread now and then
    level = np.array([DARK + (LIT - DARK) * rig.lit(m - exposure / 2, m + exposure / 2) for m in mid]) + rng.normal(
        0, 1, len(mid)
    )
    return t_on, ready, (mid if driver else ready), level


@pytest.mark.parametrize("tau", [0.012, 0.024, 0.031, 0.058])
def test_the_estimate_recovers_the_latency_within_its_own_spread(tau):
    t_on, ready, stamp, level = draw(tau)
    r = latency.estimate(t_on, ready, stamp, level, DARK, LIT, TF)
    assert abs(r.tau_ready - tau) < max(1.0e-3, 2.5 * r.se)  # ≈ ±0.4 ms, 60 flashes
    assert abs(r.tau_stamp) < 1e-3  # a driver stamp is the exposure: no lag
    assert r.n == 60 and r.rejected == 0 and 0.0003 < r.se < 0.002
    assert (
        0.5 < r.sd_flash / (TF / np.sqrt(12)) < 2.0
    )  # the uniform phase's scatter plus jitter (a MAD-based sd reads a uniform ~1.3x high: conservative)


def test_without_driver_stamps_the_stamp_lag_is_the_whole_latency():
    t_on, ready, stamp, level = draw(0.024, driver=False)
    r = latency.estimate(t_on, ready, stamp, level, DARK, LIT, TF)
    assert r.tau_stamp == pytest.approx(0.024, abs=1e-3)


def test_stalled_threads_do_not_move_the_median():
    t_on, ready, stamp, level = draw(0.024, outlier=0.1)
    r = latency.estimate(t_on, ready, stamp, level, DARK, LIT, TF)
    assert abs(r.tau_ready - 0.024) < 2e-3


def test_the_flashers_own_delay_is_taken_off_and_widens_the_spread():
    t_on, ready, stamp, level = draw(0.024)
    base = latency.estimate(t_on, ready, stamp, level, DARK, LIT, TF)
    r = latency.estimate(t_on, ready, stamp, level, DARK, LIT, TF, delay=0.004, delay_sd=0.002)
    assert r.tau_ready == pytest.approx(
        base.tau_ready - 0.004, abs=1e-9
    )  # the light came later than the command: less of the delay is the camera's
    assert r.se > base.se and r.se >= 0.002


def test_over_the_gate_stops_and_never_compensates():
    r = latency.estimate(*draw(0.036)[:1], *draw(0.036)[1:], DARK, LIT, TF)
    assert r.tau_ready > latency.H7_S and r.verdict.startswith("STOP")
    assert "do not compensate" in r.verdict
    assert latency.estimate(*draw(0.012), DARK, LIT, TF).verdict == "PASS"
    assert latency.verdict(0.029, 0.002).startswith("MARGINAL") and latency.verdict(0.0301, 0.0).startswith("STOP")


def test_an_led_that_is_not_seen_is_an_error_not_a_number():
    t_on, ready, stamp, level = draw(0.024)
    with pytest.raises(RuntimeError, match="LED is not seen"):
        latency.estimate(t_on, ready, stamp, np.full_like(level, DARK), DARK, LIT, TF)


def test_a_frame_before_the_switch_that_is_already_lit_is_not_taken_for_its_effect():
    """The LED stuck on: every 'first lit frame' has a lit frame before it: all rejected."""
    t_on, ready, stamp, level = draw(0.024)
    with pytest.raises(RuntimeError, match="usable flashes"):
        latency.estimate(t_on, ready, stamp, np.full_like(level, LIT), DARK, LIT, TF)


def test_the_probe_reads_the_roi():
    from hw.camera import Frame

    p = latency.Probe(roi=(2, 2, 6, 6))
    img = np.zeros((10, 10), np.uint8)
    img[2:6, 2:6] = 100
    p(img, Frame(1.0, 1.02, None, np.zeros(2)), None)
    assert p.arrays()[2][0] == 100 and p.arrays()[0][0] == 1.02


def test_the_lamps_recording_gives_the_stamp_lag(tmp_path):
    """camd's video of the lamp switched at random times: a frame is stamped `lag` after its exposure (#783)."""
    rng, lag, rtt = np.random.default_rng(0), 0.020, 0.003
    t_cmd = np.cumsum(rng.uniform(0.45, 0.6, 30)) + 100.0
    exposure = np.arange(99.8, t_cmd[-1] + 0.5, TF)
    on = t_cmd + rtt / 2  # the lamp switches when the command arrives
    lit = np.array([any(0 <= e - t < 0.25 for t in on) for e in exposure])
    out = cv2.VideoWriter(str(tmp_path / "video.avi"), cv2.VideoWriter.fourcc(*"MJPG"), 90, (64, 48), False)
    for up in lit:
        out.write(np.full((48, 64), 180 if up else 60, np.uint8))
    out.release()
    (tmp_path / "rows.jsonl").write_text("".join(json.dumps({"mono": e + lag}) + "\n" for e in exposure))
    res = latency.of_video(tmp_path, [(float(t), float(t) + rtt) for t in t_cmd])
    assert res.n == 30 and abs(res.tau_stamp - lag) < 0.0015 and res.verdict == "PASS"


@pytest.mark.parametrize("profile", ["ball", "board"])
def test_the_lamp_measures_the_profile_asked_for_and_leaves_camd_where_it_was(tmp_path, monkeypatch, profile):
    """`lamp` end to end through camd's own HTTP face, a software camera (tau 50 ms) and a hub whose `light set` switches its LED. Over the
    30 ms gate: the ball stream's is refused (nothing stored), the board stream's is stored."""
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    monkeypatch.setattr(camd, "OUT", tmp_path / "board")  # (read at import)
    rig, profiles, asked = FlashRig(), [], []

    def source(profile):
        profiles.append(profile)
        return LedSource(rig, fps=30.0 if profile == "board" else 100.0, tau=0.05, driver_stamps=False)

    class Hub:
        def __init__(self, url):
            self.level = 0.0

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return None

        def command(self, msg):
            from host.calrun import camdctl

            kw = {k: v for k, v in msg.items() if k not in ("type", "action")}
            result = camdctl.camd_control(msg["action"], **kw)
            if not result.get("ok"):
                raise RuntimeError(result.get("msg"))

        def ask(self, msg, timeout=10.0):
            assert msg.get("type") != "camd"
            if msg["action"] == "set":
                self.level = msg["level"]
                rig.edges.append((time.monotonic(), self.level > 0.5))
            asked.append(msg["action"])
            return {"level": self.level}

    d = camd.Camd(source, Target())
    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(d, threading.Semaphore(1)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    from host.camera import camproxy

    monkeypatch.setattr(camproxy, "CAMD", f"http://127.0.0.1:{server.server_address[1]}")
    monkeypatch.setattr(paths, "url", lambda name: f"http://127.0.0.1:{server.server_address[1]}")
    monkeypatch.setattr("host.client.api.Client", Hub)
    try:
        res = latency.lamp("real", 12, save=True, profile=profile)
    finally:
        server.shutdown()
    record = json.loads(next(paths.board_dir().glob("lamp-*/latency.json")).read_text())
    assert record["profile"] == profile and record["frame_s"] == pytest.approx(
        0.01 if profile == "ball" else 1 / 30, abs=0.002
    )
    assert res.tau_stamp == pytest.approx(0.05, abs=0.012)
    assert record["verdict"].startswith("STOP" if profile == "ball" else "PASS") and ("adopt" in asked) == (
        profile == "board"
    )
    assert profiles == (["board", "ball", "board"] if profile == "ball" else ["board"]) and d.profile == "board"
