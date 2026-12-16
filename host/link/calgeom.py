"""The calibration's geometry stamp: the rig a calibration's numbers were made for (pure dict functions; stdlib only).

A store write on the real machine stamps the file with the rig's geometry (host/cal/calstore.py); a file stamped for another rig is refused,
naming both values (check_geom). `host.tools.calcli restamp` moves the stamp to this rig."""

from __future__ import annotations

import hashlib
import json
from host.link.calmodel import CalibrationError


def _refuse(msg: str) -> None:
    raise CalibrationError(msg)


def geom_of(rig: dict) -> dict:
    """The geometry a calibration's numbers are made for, read from rig JSON (the one source of the lengths: cad/hardware.json feeds it, and
    the host never imports twin/). `lower` carries crank_rest_deg (lengthen/raise_rest move it with the crank); 1e-3 mm is the stamp's
    precision. No timestamp: the stamp must compare equal for the same rig (the store's write record says when)."""
    legs = rig["legs"]

    def mm(v) -> float:
        return round(float(v), 3)

    return {
        "ratio": float(rig["gearbox"]["ratio"]),
        "crank_len_mm": [mm(leg["crank_len"]) for leg in legs],
        "pivot": [[mm(x) for x in leg["pivot"]] for leg in legs],
        "lower": [[mm(x) for x in leg["lower"]] for leg in legs],
        "rig_sha": hashlib.sha256(json.dumps(rig, sort_keys=True).encode()).hexdigest()[:16],
    }


def geom_diff(stamp: dict, now: dict, tol_mm: float = 0.1) -> list[str]:
    """What differs between a file's stamp and the rig's geometry, in words (empty: the same within tol_mm)."""
    out = []
    if stamp.get("ratio") != now["ratio"]:
        out.append(f"gear ratio {stamp.get('ratio')} vs rig {now['ratio']}")
    for key in ("crank_len_mm", "pivot", "lower"):
        if len(stamp.get(key, [])) != len(now[key]):
            out.append(f"{key}: {len(stamp.get(key, []))} legs vs rig {len(now[key])}")
    for i, (a, b) in enumerate(zip(stamp.get("crank_len_mm", []), now["crank_len_mm"], strict=False)):
        if abs(a - b) > tol_mm:
            out.append(f"leg {i} crank_len {a:g} mm vs rig {b:g} mm")
    for key in ("pivot", "lower"):
        for i, (a, b) in enumerate(zip(stamp.get(key, []), now[key], strict=False)):
            d = max(abs(x - y) for x, y in zip(a, b, strict=True))
            if d > tol_mm:
                out.append(f"leg {i} {key} off by {d:.3f} mm")
    return out


def check_geom(doc: dict, rig: dict | None, tol_mm: float = 0.1) -> list[str]:
    """The geometry gate (real machine only; rig None: nothing to check). A file stamped for another geometry is refused, naming both values
    (the oscar rig's CAD-era 68.8 mm crank against a file made on felix at 108.6 mm, F18). No stamp: a warning, and the first real write stamps it."""
    if rig is None:
        return []
    stamp = doc.get("geom")
    if not isinstance(stamp, dict):
        return [
            "no geometry stamp: the file was not made against a rig (check `host.tools.calcli status` for crank_len; the first real write stamps it)"
        ]
    diff = geom_diff(stamp, geom_of(rig), tol_mm)
    if diff:
        _refuse(
            "[geom_mismatch] the calibration was made for another geometry: "
            + "; ".join(diff)
            + ". Use the rig this machine was built "
            "with, or, once the numbers are checked against it, `host.tools.calcli restamp --by NAME`"
        )
    return []
