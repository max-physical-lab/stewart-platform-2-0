"""The plate IMU's identified calibration: the calibration file's `imu` section, built here (`section`) and read here (`of`); its one writer is
the hub's adopt (`calrun.adopt`, host/calrun/caladopt.py; actor `ident:imu`, host/cal/calrules.py: no other actor may change the section).
Offline analysis (host/analysis/imuana.py) writes no store. An agent reads it back with `cal status` (`imu`: the lean, its sds, `fresh`).

What it holds (units as host/cal/imudyn.py, which identifies them; the model there):
    gyro   w = k_g ⊙ (Aᵀ ω(t − τ)) + b_g
    accel  f = k_a ⊙ (Aᵀ [Rᵀ (ä/g0 + v) + (α × r + ω × (ω × r))/g0]) + b_a,   v = rotvec([lx, ly, 0]) e_z
- `A` (3×3, rows): its columns are the sensor's x, y, z in the plate's frame (one die: the gyro's and the accelerometer's);
- `gyro`: `k` (3), `bias_rad_s` (3), `tau_s`; `accel`: `k` (3), `bias_g` (3);
- `level_rad` (2): the base's tilt, the true vertical `v` in the base's frame; `r_mm` (3): the IMU's place on the plate;
- `source` (the record it was fitted on), `at`, `rms`: {`tilt_deg` (the holds' IMU-vs-encoder tilt, rms), `gyro_dps`};
- `lean` (from `section_of_identity`, host/cal/imuid.py): how crooked the board sits, the turns about the plate's axes against the CAD's frame with their
  sds (`board_deg`, `board_sd_deg`), the normal's lean, the base's level and sd: what the system shows. Derived from `A` and `level_rad`: nothing reads it back.

Why it is stored (#418): read as the CAD's frame with no bias, the accelerometer's ~146 mg z bias turns gravity by ~9.5° (sweep6-1207: every
IMU whole-turn choice refused at a 9.3° floor); the static fit with the gyro's mount leaves the six holds 0.05-0.15° from the encoders.
No section: `ideal` (the CAD's frame, unit gain, no bias, a level base): the emulator's sensor (host/emu/espwire.py)."""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
from numpy.typing import ArrayLike

ACTOR = "ident:imu"
KEY = "imu"
EZ = np.array([0.0, 0.0, 1.0])


@dataclass(frozen=True)
class Cal:
    A: np.ndarray  # (3, 3) the sensor's axes in the plate's frame (columns)
    ka: np.ndarray  # (3,) the accelerometer's sensitivity
    ba: np.ndarray  # (3,) g: its bias
    level: np.ndarray  # (2,) rad: the base's tilt
    rev: int | None = None  # the calibration rev it was read at (None: ideal)
    kg: np.ndarray = field(default_factory=lambda: np.ones(3))  # (3,) the gyro's sensitivity
    r_mm: np.ndarray | None = None  # (3,) mm: the IMU's place on the plate, the lever arm (None: not stored)

    @property
    def up(self) -> np.ndarray:
        """The true vertical in the base's frame (unit)."""
        lx, ly = (float(x) for x in self.level)
        th = float(np.hypot(lx, ly))
        if th < 1e-15:
            return EZ.copy()
        k = np.array([lx, ly, 0.0]) / th
        return EZ * np.cos(th) + np.cross(k, EZ) * np.sin(th) + k * (k @ EZ) * (1 - np.cos(th))

    def specific_force(self, f: ArrayLike) -> np.ndarray:
        """The accelerometer's reading (g, sensor axes) with its bias and gain removed."""
        return (np.asarray(f, float) - self.ba) / self.ka


def ideal(rig: dict | None = None) -> Cal:
    from host.sense import imumount as IM  # lazy: the rig

    return Cal(IM.sensor_axes(rig), np.ones(3), np.zeros(3), np.zeros(2))


def attitude(ik, q, guess=None) -> np.ndarray:
    """The plate's rotation matrix (plate to base) the FK of the crank angles `q` (rad, calibrated) gives. ValueError: no pose closes. The route
    the IMU's checks take from the reads to an attitude (host/calrun/slipsolve.py `tilt_rms`, imuturn.py; imusearch.py is the same in a compiled loop).
    Other modules build rotations from scipy directly (bench/ballreplay.py, host/emu/imusim.py, host/analysis/imuana.py): not routed here (#858)."""
    from scipy.spatial.transform import Rotation  # lazy: scipy

    pose = ik.forward(np.asarray(q, float), np.zeros(6) if guess is None else guess)
    return Rotation.from_euler("ZYX", pose[[5, 4, 3]], degrees=True).as_matrix()


def plate_vertical(ik, up, q, guess=None) -> np.ndarray:
    """The unit vertical (`up`: the true one in the base's frame, `Cal.up`, or `EZ` for a level base) the FK of `q` puts in the plate's frame.
    ValueError: no pose closes."""
    return attitude(ik, q, guess).T @ up


def put_level(section: dict, doc: dict, source: str, at: str) -> None:
    """host/cal/imuid.py level_from_stills' result into the stored section: the level and the accelerometer; the mount and the gyro stay."""
    section["level_rad"] = np.radians(doc["level_deg"]).tolist()
    section["accel"] = {"k": list(map(float, doc["k"])), "bias_g": list(map(float, doc["bias_g"]))}
    if "lean" in section:
        section["lean"] |= {"base_level_deg": doc["level_deg"], "base_level_sd_deg": doc["level_sd_deg"]}
    section["level_source"], section["at"] = source, at


def stale(history) -> bool:
    """Whether the stored section no longer stands (host/cal/imuid.py freshness: a later change of what it was measured through)."""
    from . import imuid  # lazy: scipy

    return imuid.freshness(history)["stale"]


def stale_why(history) -> str | None:
    """Why a stored section no longer stands, in the words every refusal and log line uses (None: it stands, or none is stored): the one place
    that names the revs that changed what the IMU was measured through."""
    from . import imuid  # lazy: scipy

    f = imuid.freshness(history)
    if not f["stale"]:
        return None
    what = "; ".join(f"rev {c['rev']} changed {', '.join(c['keys'])}" for c in f["changed_after"])
    return f"the IMU calibration (rev {f['fitted_at_rev']}) is older than the zeros ({what}): measure it again (imurec level) first"


def refuse_stale(history, verb: str) -> None:
    """ValueError `verb: <stale_why>` when the stored section no longer stands: a fit through it would write what the newer zeros disagree with (#789, #812)."""
    why = stale_why(history)
    if why is not None:
        raise ValueError(f"{verb}: {why}")


def trim_why(doc: dict, history) -> str | None:
    """Why `trim_deg` gives none while a section is stored (None: it is applied, or there is no section to apply)."""
    return stale_why(history) if isinstance(doc.get(KEY), dict) else None


def trim_deg(doc: dict, history) -> np.ndarray:
    """(roll, pitch) deg to command so that the plate is level to gravity: the stored section's `level_rad` (the true vertical in the encoders'
    frame) while it is fresh (`stale`), else none."""
    s = doc.get(KEY)
    if not isinstance(s, dict) or stale(history):
        return np.zeros(2)
    return np.degrees(np.asarray(s["level_rad"], float))


def angle_deg(a, b) -> float:
    """deg between two unit vectors."""
    return float(np.degrees(np.arccos(np.clip(np.asarray(a) @ np.asarray(b), -1.0, 1.0))))


def of(doc: dict, rig: dict | None = None) -> Cal:
    """The stored calibration of the calibration file `doc`, else `ideal`."""
    s = doc.get(KEY)
    if not isinstance(s, dict):
        return ideal(rig)
    return Cal(
        np.asarray(s["A"], float).reshape(3, 3),
        np.asarray(s["accel"]["k"], float),
        np.asarray(s["accel"]["bias_g"], float),
        np.asarray(s["level_rad"], float),
        doc.get("rev"),
        np.asarray(s.get("gyro", {}).get("k", np.ones(3)), float),
        r_mm=None if s.get("r_mm") is None else np.asarray(s["r_mm"], float),
    )


def section_of_identity(doc: dict, source: str, at: str, r_mm=None) -> dict:
    """The `imu` section from host/cal/imuid.py's identification `doc` (its gate must have passed: ValueError otherwise, with its reasons). The lever
    arm is not measured by that identification: `r_mm` is the stored section's, kept."""
    if not doc["gate"]["pass"]:
        raise ValueError("the IMU identification did not pass its gate: " + "; ".join(doc["gate"]["why"]))
    g, st, L = doc["gyro"], doc["static"], doc["lean"]
    return {
        "A": np.asarray(g["A"], float).tolist(),
        "gyro": {"k": list(map(float, g["k"])), "bias_rad_s": np.radians(g["bias_dps"]).tolist(), "tau_s": float(g["tau_ms"]) * 1e-3},
        "accel": {"k": list(map(float, st["k"])), "bias_g": list(map(float, st["bias_g"]))},
        "level_rad": np.radians(st["level_deg"]).tolist(),
        "r_mm": None if r_mm is None else list(map(float, r_mm)),
        "source": source,
        "at": at,
        "rms": {"tilt_deg": st["tilt_vs_encoders_rms_deg"], "gyro_dps": g["rms_dps"]},
        "lean": {
            "board_deg": L["board_deg"],
            "board_sd_deg": L["board_sd_deg"],
            "normal_lean_deg": L["normal_lean_deg"],
            "total_deg": L["total_deg"],
            "base_level_deg": L["base_level_deg"],
            "base_level_sd_deg": st["sd_with_mount"]["level_deg"],
            "runs": len(doc["runs"]),
            "stills": doc["stills"],
        },
    }


def section(report: dict, source: str, at: str) -> dict:
    """The `imu` section from an identification report (host/cal/imureport.py summary: `gyro`, `static`, `lever`). ValueError without the
    static fit (fewer than 4 holds: no accelerometer bias)."""
    g, st = report["gyro"], report.get("static")
    if st is None:
        raise ValueError("the report has no static fit (fewer than 4 holds): no accelerometer bias to store")
    j = g["joint"]
    out = {
        "A": np.asarray(g["A"], float).tolist(),
        "gyro": {"k": list(map(float, j["k"])), "bias_rad_s": np.radians(j["bias_dps"]).tolist(), "tau_s": float(j["tau_ms"]) * 1e-3},
        "accel": {"k": list(map(float, st["k"])), "bias_g": list(map(float, st["bias_g"]))},
        "level_rad": np.radians(st["level_deg"]).tolist(),
        "r_mm": list(map(float, report["lever"]["r_mm"])) if "lever" in report else None,
        "source": source,
        "at": at,
        "rms": {"tilt_deg": float(np.sqrt(np.mean(np.square(st["tilt_vs_encoders_deg"])))), "gyro_dps": float(j["rms_dps"])},
    }
    for k in ("k", "bias_g"):
        if len(out["accel"][k]) != 3:
            raise ValueError(f"accel.{k}: want 3 values")
    if np.asarray(out["A"]).shape != (3, 3):
        raise ValueError("A: want 3×3")
    return out
