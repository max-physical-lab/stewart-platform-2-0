"""A camera and an LED that exist only in software, with a known latency: what `ident.camlatency`'s self-test and tests run against.

`FlashRig` is the world: the LED's on/off edges on the host clock. `LedSource` is a camera looking at it: frames at `fps`,
each exposed over `exposure` seconds around its stamp (a random phase), the pixel level the share of that window the LED was
lit, the frame at the host `tau` (+ jitter) after the exposure's middle. `RigFlasher` switches the LED, `delay` after its
command. What a measurement should give back: τ = `tau` plus the detector's time (`ready` includes it: ~2 ms of CPU on a quiet
host; on a loaded one threads stall and the median still holds), stamp lag 0 (the driver's stamp is the exposure's middle; without
driver stamps the stamp is the arrival: `tau`). Wall-paced: run it on a quiet machine (the self-test: `ident.camlatency flash --selftest`).
"""

from __future__ import annotations

import time

import numpy as np

from .source import Grab, Source, Want, always

DARK, LIT = 40, 200


class FlashRig:
    def __init__(self) -> None:
        self.edges: list[tuple[float, bool]] = []  # (host time, on)

    def lit(self, t0: float, t1: float) -> float:
        """The share of [t0, t1] the LED was on."""
        on, t, acc = False, t0, 0.0
        for te, state in self.edges:
            if te <= t0:
                on = state
            elif te < t1:
                acc += (te - t) * on
                t, on = te, state
        return (acc + (t1 - t) * on) / (t1 - t0)


class RigFlasher:
    def __init__(self, rig: FlashRig, delay: float = 0.0, declared: float | None = None, declared_sd: float = 0.0):
        """`delay`: how long after the command the LED really switches; `declared`: what the measurement is told."""
        self.rig, self.actual = rig, delay
        self.delay = delay if declared is None else declared
        self.delay_sd = declared_sd

    def set(self, on: bool) -> float:
        t = time.monotonic()
        self.rig.edges.append((t + self.actual, on))
        return t


class LedSource(Source):
    def __init__(
        self,
        rig: FlashRig,
        fps: float = 120.0,
        tau: float = 0.024,
        jitter: float = 0.001,
        exposure: float = 0.002,
        driver_stamps: bool = True,
        size: tuple[int, int] = (320, 240),
        seed: int = 0,
    ):
        self.rig, self.fps, self.tau, self.jitter, self.exposure = rig, fps, tau, jitter, exposure
        self.driver_stamps, self.size = driver_stamps, size
        self.rng = np.random.default_rng(seed)
        self.t0 = time.monotonic() + float(self.rng.uniform(0, 1 / fps))  # the first exposure's middle
        self.k, self.closed = 0, False
        self.info = {"source": "fake:led", "fps": fps, "size": size, "tau_true": tau}

    def read(self, want: Want = always) -> Grab | None:  # (it makes every frame: `want` is not asked)
        mid = self.t0 + self.k / self.fps
        recv = mid + self.tau + float(self.rng.normal(0, self.jitter))
        while not self.closed and time.monotonic() < recv:
            time.sleep(2e-4)
        if self.closed:
            return None
        level = DARK + (LIT - DARK) * self.rig.lit(mid - self.exposure / 2, mid + self.exposure / 2)
        img = np.clip(level + self.rng.normal(0, 1.0, (self.size[1], self.size[0])), 0, 255).astype(np.uint8)
        self.k += 1
        return Grab(img, recv, mid if self.driver_stamps else None, self.k - 1)

    def close(self) -> None:
        self.closed = True
