"""H7: how long after the exposure the host has the frame (docs/bringup.md §4). Measured, never tuned around.

lab: a second camera opener. It runs only while camd is stopped: usb: is refused while camd holds the camera (vision/camowner.py).

    uv run python -m ident.camlatency flash --camera usb:0 --serial <device> [--n 40]
    uv run python -m ident.camlatency flash --selftest [--tau-ms 24]       # a software camera and LED of known latency
    uv run python -m ident.camlatency shake DIR [DIR …]                    # the §4 method on recorded dossiers (ident/dossier.py)
    uv run python -m ident.camlatency lamp [--hub real] [--profile ball] [--n 40] [--save]  # on the camera's machine, camd and the hub running

**flash**: an LED in the camera's view is switched on, `n` times at random times (never aligned with the frame clock), and the
host clock says when it was commanded (`Flasher.set` returns it; the LED's own delay after the command, `delay` ± `delay_sd`,
is the flasher's declared property and enters the answer). Each time, the first frame lit by more than half (its pixel level
between the dark and lit baselines) is found; its arrival (`Frame.ready`: after decode and detection, what the filters get)
and its driver stamp (`Frame.t` before the stamp-lag correction) are compared with the switch. An exposure that ends at a
random phase after the switch makes the first lit frame's middle fall on average half a frame period `Tf` after it
(uniform on (0, Tf]), so **τ̂ = median(ready − switch) − Tf/2** (exposure middle → host), the same for the stamp (the
`stamp lag`, what `--stamp-lag` takes). Spread: the median's standard error over n flashes (robust per-flash sd ≈ Tf/√12 plus USB jitter) and the
flasher's declared delay uncertainty. A **screen** is not a flasher here: a display adds 30–60 ms of unmeasured delay (more than
the gate) and the headless OpenCV has no window; use an LED on a GPIO (the G474's, or a serial board: `SerialFlasher`).
**shake**: `ident/latency.py` on the dossier's `latency` run (markers on the plate shaken by the multisine against the encoders'
prediction); several dossiers give the spread of repeats.

**lamp**: flash's estimate on the served pipeline, the machine's own lamp (`light set`) as the LED and camd's video as the
frames (their `mono` is the stamp the hub's ball head gets). The camera's two modes (`--profile`) are stored apart: `--save` writes
the calibration's `latency` (board) or `latency.ball`, which the hub gives the ball head as its stamp lag at its next start.

Verdict against the 30 ms Return needs (H7): τ̂ above it: **STOP** (exit 2), reported, nothing compensated; τ̂ + 2σ above:
MARGINAL (3); else PASS (0). Only `lamp --save` writes a latency, and never one that says STOP. Return reads the ball stream, so
`lamp --profile board` is not gated: its delay (about 60 ms on the real camera) is a stamp to correct by, whatever its size.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.request
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Callable, Protocol, cast

import numpy as np

from core import owner, paths
from core.rig import rig_of
from host.link.linkio import open_serial

H7_S = 0.030


class Flasher(Protocol):
    delay: float  # s from `set` to the light really switching (declared by whoever wired it: not measured here)
    delay_sd: float

    def set(self, on: bool) -> float:
        """Switch the LED; the host clock just before the command went out."""
        ...


class SerialFlasher:
    """An LED board on a serial port that switches on a byte (b"1" on, b"0" off): `delay` is the board's, ~1 ms for a native USB-CDC one."""

    def __init__(
        self,
        port: str,
        baud: int = 115200,
        on: bytes = b"1",
        off: bytes = b"0",
        delay: float = 0.001,
        delay_sd: float = 0.001,
        clock: Callable[[], float] = time.monotonic,
    ):
        owner.refuse_if_owned("ident.camlatency", "that port is the G474's: the LED board is another", device=port)

        self.ser, self.on, self.off, self.delay, self.delay_sd, self.clock = (
            open_serial(port, baud),
            on,
            off,
            delay,
            delay_sd,
            clock,
        )

    def set(self, on: bool) -> float:
        t = self.clock()
        self.ser.write(self.on if on else self.off)
        self.ser.flush()
        return t


@dataclass
class Result:
    n: int
    rejected: int
    tau_ready: float  # s: exposure middle -> the frame at the host (H7)
    tau_stamp: float  # s: exposure middle -> the stamp the Frame carries (the stamp lag)
    sd_flash: float  # s: one flash's scatter
    se: float  # s: the answer's 1 sigma (n flashes and the flasher's declared delay)
    tf: float
    verdict: str

    def lines(self) -> list[str]:
        ms = 1e3
        return [
            f"flashes {self.n} used, {self.rejected} rejected (a dark frame before, or never lit)",
            f"frame period Tf = {self.tf * ms:.2f} ms, per-flash scatter {self.sd_flash * ms:.2f} ms",
            f"exposure -> host (H7): tau = {self.tau_ready * ms:.1f} +- {self.se * ms:.1f} ms",
            f"exposure -> stamp (stamp lag, for --stamp-lag): {self.tau_stamp * ms:.1f} +- {self.se * ms:.1f} ms",
            f"verdict: {self.verdict}",
        ]


def verdict(tau: float, sd: float) -> str:
    if tau > H7_S:
        return "STOP: tau is over the 30 ms gate (H7). Report it; do not compensate or tune around it."
    if tau + 2 * sd > H7_S:
        return "MARGINAL: tau is under the gate but within 2 sigma of it; measure again."
    return "PASS"


def estimate(
    t_on, ready, stamp, level, b0: float, b1: float, tf: float, delay: float = 0.0, delay_sd: float = 0.0
) -> Result:
    """τ from the flashes' command times `t_on` and the frames' arrival `ready`, stamp, pixel `level` (each sorted by arrival);
    b0, b1: the dark and lit baselines. Module doc."""
    ready, stamp, level = (np.asarray(a, float) for a in (ready, stamp, level))
    s = (level - b0) / (b1 - b0)
    dr, ds, bad = [], [], 0
    for t in np.asarray(t_on, float):
        on = t + delay
        idx = np.flatnonzero((ready > on) & (s > 0.5))
        if len(idx) == 0 or (idx[0] > 0 and s[idx[0] - 1] > 0.5) or stamp[idx[0]] < on - tf:
            bad += 1
            continue
        dr.append(ready[idx[0]] - on)
        ds.append(stamp[idx[0]] - on)
    if len(dr) < 3:
        raise RuntimeError(f"only {len(dr)} usable flashes of {len(t_on)}: the LED is not seen (ROI, level, exposure)")
    n = len(dr)
    sd = 1.4826 * float(
        np.median(np.abs(np.array(dr) - np.median(dr)))
    )  # robust per-flash scatter (≈ Tf/√12 + jitter, quiet)
    se = float(
        np.hypot(1.2533 * sd / np.sqrt(n), delay_sd)
    )  # the median's standard error, and the flasher's declared delay
    tau, tau_s = (
        float(np.median(dr)) - tf / 2,
        float(np.median(ds)) - tf / 2,
    )  # medians: a flash that met a stalled thread is an outlier
    return Result(n, bad, tau, tau_s, sd, se, tf, verdict(tau, se))


def measure(
    probe: Probe,
    flasher: Flasher,
    n: int = 40,
    hold: float = 0.25,
    wait: tuple[float, float] = (0.3, 0.6),
    seed: int = 0,
    clock: Callable[[], float] = time.monotonic,
) -> Result:
    """Run the flashes against a started `VisionSensor` whose `probe` is this `Probe` (below), and estimate."""
    rng = np.random.default_rng(seed)
    flasher.set(False)
    time.sleep(0.6)
    b0 = probe.median(clock() - 0.4)
    flasher.set(True)
    time.sleep(0.6)
    b1 = probe.median(clock() - 0.4)
    flasher.set(False)
    if b1 - b0 < 20:
        raise RuntimeError(f"the LED barely changes the ROI ({b0:.0f} -> {b1:.0f} gray levels): aim, ROI, exposure")
    t_on = []
    for _ in range(n):
        time.sleep(float(rng.uniform(*wait)))
        t_on.append(flasher.set(True))
        time.sleep(hold)
        flasher.set(False)
        time.sleep(0.15)
    time.sleep(0.2)
    ready, stamp, level = probe.arrays()
    per = np.diff(stamp)
    tf = float(np.median(per[per > 0])) if len(per) else 1 / 120
    return estimate(t_on, ready, stamp, level, b0, b1, tf, flasher.delay, flasher.delay_sd)


class Probe:
    """Collects (ready, stamp, ROI level) per frame; `sensor.probe = Probe(roi)`. The stamp is the Frame's own, un-corrected."""

    def __init__(self, roi: tuple[int, int, int, int] | None = None, stamp_lag: float = 0.0):
        self.roi, self.rows, self.stamp_lag = roi, [], stamp_lag

    def __call__(self, gray, frame, grab) -> None:
        x0, y0, x1, y1 = self.roi or (
            gray.shape[1] // 4,
            gray.shape[0] // 4,
            3 * gray.shape[1] // 4,
            3 * gray.shape[0] // 4,
        )
        self.rows.append((frame.ready, frame.t + self.stamp_lag, float(gray[y0:y1, x0:x1].mean())))

    def arrays(self) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        r = np.array(self.rows)
        return r[:, 0], r[:, 1], r[:, 2]

    def median(self, since: float) -> float:
        r = np.array(self.rows)
        return float(np.median(r[r[:, 0] >= since, 2]))


def of_video(d: Path, marks: list[tuple[float, float]]) -> Result:
    """`estimate` over camd's recording `d` (video.avi, rows.jsonl) of the lamp's switches to full, each (command sent, answered) on
    the frames' clock. The lamp switches when the command arrives: half the round trip."""
    import cv2  # lazy: the recording's frames

    mono = np.array([json.loads(x)["mono"] for x in (d / "rows.jsonl").read_text().splitlines()])
    cap, level = cv2.VideoCapture(str(d / "video.avi")), []
    while (got := cap.read())[0]:
        level.append(float(got[1].mean()))
    m = min(len(mono), len(level))
    mono, lv = mono[:m], np.array(level[:m])
    t_on = np.array([t0 for t0, _ in marks])
    b0 = float(np.median(np.concatenate([lv[(mono > t - 0.08) & (mono < t)] for t in t_on])))
    b1 = float(np.median(np.concatenate([lv[(mono > t + 0.1) & (mono < t + 0.18)] for t in t_on])))
    if not b1 - b0 > 5:
        raise RuntimeError(f"the lamp barely changes the picture ({b0:.0f} -> {b1:.0f} gray levels)")
    rtt = float(np.median([t1 - t0 for t0, t1 in marks]))
    return estimate(t_on, mono, mono, lv, b0, b1, float(np.median(np.diff(mono))), rtt / 2, 0.001)


def lamp(hub: str, n: int, save: bool, dim: float = 0.2, profile: str = "board") -> Result:
    """`of_video` with the machine's lamp switched `dim` -> full `n` times while camd records at `profile` (the module docstring)."""
    from host.client.api import Client  # lazy: defers aiohttp

    name, rng = f"lamp-{int(time.time())}", np.random.default_rng(0)
    marks: list[tuple[float, float]] = []  # (command sent, answered) of each switch to full
    with Client(paths.url(hub)) as c:

        def camd(
            action: str, **kw
        ) -> None:  # (through the hub, #1212: camd control only under its lease; the /status read below stays direct)
            c.ask({"type": "camd", "action": action, **kw})

        def light(level: float) -> tuple[float, float]:
            t0 = time.monotonic()
            c.ask({"type": "light", "action": "set", "level": level})
            return t0, time.monotonic()

        with urllib.request.urlopen(paths.url("camd") + "/status", timeout=10) as r:
            status = json.load(r)
        before = status["profile"]
        if before != profile and status["subscribers"]:
            raise RuntimeError(f"camd is at the {before} profile with a subscriber: not switched under it")
        was = cast("dict[str, float]", c.ask({"type": "light", "action": "get"}))["level"]
        try:
            if before != profile:
                camd("profile", name=profile)
                time.sleep(3.0)  # (the camera reopens)
            camd("record", name=name, mode="video", seconds=min(n * 0.7 + 5, 120))
            time.sleep(1.0)
            for _ in range(n):
                light(dim)
                time.sleep(float(rng.uniform(0.2, 0.3)))
                marks.append(light(1.0))
                time.sleep(0.2)
        finally:
            light(was)
            camd("stop", mode="video")
            if before != profile:
                camd("profile", name=before)
        d = paths.board_dir() / name
        res = of_video(d, marks)
        if profile == "board":  # (H7 is Return's need, on the ball stream: the board's is corrected for, not gated)
            res = replace(res, verdict="PASS")
        record = {
            "verdict": res.verdict,
            "tau": res.tau_stamp,
            "sd": res.se,
            "n": res.n,
            "profile": profile,
            "frame_s": res.tf,
        }
        record["marks"] = (
            marks  # (with video.avi and rows.jsonl: what `of_video` needs to compute the record again, #1056)
        )
        (d / "latency.json").write_text(json.dumps(record, indent=1))
        if save and not res.verdict.startswith(
            "STOP"
        ):  # (the hub holds the calibration: it stores the record, host/calrun/caladopt.py)
            print(c.ask({"type": "calrun", "action": "adopt", "kind": "latency", "name": name}, timeout=30.0))
    return res


def shake(dirs: list[Path]) -> dict:
    """ident/latency.py on each dossier's `latency` run: τ̂ per dossier and across repeats."""
    from ident import latency  # lazy: defers numba
    from ident.dossier import Dossier  # lazy: defers cv2/numba
    from host.sense.marker import local_of  # lazy: defers cv2/numba
    from ident.validate import _env  # lazy: defers cv2/numba/scipy

    rig, ik, cam = _env()[:3]
    local = local_of(cam)
    taus = [latency.estimate(Dossier(d).run("latency"), ik, cam, local)["tau"] for d in dirs]
    sd = float(np.std(taus, ddof=1)) if len(taus) > 1 else float("nan")
    return {
        "taus": taus,
        "tau": float(np.mean(taus)),
        "sd": sd,
        "verdict": verdict(float(np.mean(taus)), sd if sd == sd else 0.0),
    }


def _code(v: str) -> int:
    """The exit status of a verdict: 0 PASS, 2 STOP, 3 marginal."""
    return 0 if v == "PASS" else 2 if v.startswith("STOP") else 3


def _args() -> argparse.Namespace:
    from vision import cli  # lazy: defers cv2/numba

    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("flash")
    cli.add_arguments(f)
    f.add_argument("--serial")
    f.add_argument("--n", type=int, default=40)
    f.add_argument("--delay-ms", type=float, default=1.0)
    f.add_argument("--delay-sd-ms", type=float, default=1.0)
    f.add_argument("--roi", help="x0,y0,x1,y1 px of the LED's image (default: the middle half)")
    f.add_argument("--selftest", action="store_true")
    f.add_argument("--tau-ms", type=float, default=24.0)
    lp = sub.add_parser("lamp")
    lp.add_argument("--hub", default="real")
    lp.add_argument("--n", type=int, default=40)
    lp.add_argument("--save", action="store_true")
    lp.add_argument(
        "--profile",
        choices=("board", "ball"),
        default="board",
        help="camd's camera mode to measure (the two are stored apart)",
    )
    s = sub.add_parser("shake")
    s.add_argument("dirs", nargs="+", type=Path)
    return ap.parse_args()


def main() -> int:
    from vision import cli, fakes  # lazy: defers cv2/numba
    from vision.sensor import VisionSensor  # lazy: defers cv2/numba

    a = _args()
    if a.cmd == "lamp":
        res = lamp(a.hub, a.n, a.save, profile=a.profile)
        print("\n".join(res.lines()))
        return _code(res.verdict)
    if a.cmd == "shake":
        r = shake(a.dirs)
        print(
            f"tau per dossier (ms): {[round(1e3 * t, 2) for t in r['taus']]}  mean {1e3 * r['tau']:.2f}  sd of repeats {1e3 * r['sd']:.2f}\nverdict: {r['verdict']}"
        )
        return _code(r["verdict"])
    from hw.camera import Camera  # lazy: defers numba

    cam = Camera(rig_of())
    roi = None
    if a.roi:
        x0, y0, x1, y1 = (int(v) for v in a.roi.split(","))
        roi = (x0, y0, x1, y1)
    probe = Probe(roi)
    if a.selftest:
        rig = fakes.FlashRig()
        flasher = fakes.RigFlasher(rig)
        src = fakes.LedSource(rig, tau=a.tau_ms / 1e3)
    else:
        if not a.serial:
            sys.exit("--serial PORT (the LED board), or --selftest")
        flasher = SerialFlasher(a.serial, delay=a.delay_ms / 1e3, delay_sd=a.delay_sd_ms / 1e3)
        src = cli.open_source(
            a.camera,
            **{k: v for k, v in cli.options(a).items() if k in ("width", "height", "fps", "fourcc", "exposure_ms")},
        )
    sensor = VisionSensor(src, cam, probe=probe)
    try:
        time.sleep(0.5)
        res = measure(probe, flasher, a.n)
    finally:
        sensor.stop()
    print("\n".join(res.lines()))
    print("sensor:", {k: v for k, v in sensor.report().items() if k != "source"})
    return _code(res.verdict)


if __name__ == "__main__":
    sys.exit(main())
