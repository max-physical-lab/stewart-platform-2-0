"""`sense`: what the machine's sensors say now, for anyone, at any time (a read: no lease, off the command thread, host/served/realreads.py).
The plate IMU: a running stream's newest sample, else one asked of the ESP (readers share it, so N of them cost at most one line per FRESH_S);
read through its stored calibration (host/cal/imucal.py). The ball: a frame of the camera sensor balance reads (host/served/realball.py).
The camera: camd's health (the picture itself is the hub's /api/camera/snap, which `sense --out FILE` saves). A sensor that says nothing
answers {why}."""

from __future__ import annotations

import threading
import time

import numpy as np

from host.cal import imucal
from host.calrun.calreads import store
from host.camera import camproxy
from host.base.fwcfg import const
from host.machine import espaux
from host.sense import imumount as IM
from host.served import realball
from host.tapes import imutape

FRESH_S = const(
    "READ_FRESH"
)  # s: a sample heard this recently answers a read as it is: the age the G474 trusts a read at (fw_cfg.h)
WAIT_S = 0.3  # s an asked sample is listened for (the ESP answers in about 1 ms; the rest is the link)
_ASKING = threading.Lock()


def _newest(link) -> tuple[str, float] | None:
    """(the line, its age s) of the newest sample heard within FRESH_S."""
    for row in reversed(espaux.recent(link, 16)):
        if row["age"] <= FRESH_S and row["text"].startswith("imu ") and IM.parse(row["text"]) is not None:
            return row["text"], row["age"]
    return None


def _sample(link) -> tuple[str, float] | None:
    """(the line, its age s): a stream's, else one asked for. ValueError: the line to the ESP was not taken (espaux.send's words)."""
    if got := _newest(link):
        return got
    with _ASKING:
        if got := _newest(link):  # (another reader asked while this one waited)
            return got
        lines = espaux.sample(link, WAIT_S)
    return next(((x, 0.0) for x in reversed(lines) if IM.parse(x) is not None), None)


def reading(f: np.ndarray, w: np.ndarray, temp: float, cal: imucal.Cal) -> dict:
    """A sample (IM.parse) in the plate's axes: the specific force (g) and body rate (deg/s; its bias is not stored, so not removed), and the plate's
    roll and pitch against gravity (deg, R = Rz·Ry·Rx; true only while it does not accelerate: |accel_g| near 1)."""
    accel = cal.A @ cal.specific_force(f)
    up = accel / np.linalg.norm(accel)
    tilt = [np.degrees(np.arctan2(up[1], up[2])), np.degrees(-np.arcsin(np.clip(up[0], -1.0, 1.0)))]
    return {
        "tilt_deg": [round(float(v), 2) for v in tilt],
        "accel_g": [round(float(v), 4) for v in accel],
        "gyro_dps": None if cal.kg is None else [round(float(v), 2) for v in np.degrees(cal.A @ (w / cal.kg))],
        "temp_c": round(float(temp), 1),
        "calibrated": cal.rev is not None,
    }


def imu(session) -> dict:
    link = session.machine.link
    if link is None:
        return {"why": "no ESP link on this machine"}
    try:
        got = _sample(link)
    except ValueError as e:
        return {"why": str(e)}
    if got is None:
        return {"why": "the ESP32-C3 gave no sample (`esp send status` says what it has)"}
    text, age = got
    heard = link.on_aux
    ranges = IM.parse_cfg(heard.cfg or "") if isinstance(heard, espaux.Heard) else None
    ranges = ranges or imutape.by_gravity(
        [IM.parse(text)]
    )  # (no range answer heard: the two ranges anything sets differ by 2 in |g|)
    if (sample := IM.parse(text, ranges)) is None:
        return {"why": f"not a sample: {text}"}
    f, w, temp, _stamp = sample
    return {"age_ms": round(age * 1000), **reading(f, w, temp, imucal.of(store(session).read()))}


def camera() -> dict:
    got = camproxy.health()
    return {k: got[k] for k in ("camera", "fps", "profile", "msg") if got.get(k) is not None}


def sense(live, page, msg: dict) -> None:
    data, took = (
        {},
        {},
    )  # (took_ms: the hub's time on each, so a slow reply says which sensor cost it, or that it was not the hub)
    for name, read in (
        ("imu", lambda: imu(live.session)),
        ("ball", lambda: realball.ball(live.session)),
        ("camera", camera),
    ):
        began = time.perf_counter()
        data[name] = read()
        took[name] = round((time.perf_counter() - began) * 1000)
    live._out({"type": "sense", "to": page, "id": msg.get("id"), "ok": True, "data": {**data, "took_ms": took}})
