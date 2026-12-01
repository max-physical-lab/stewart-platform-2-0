"""The identified legs the simulated machine is built on: one file, written from the real machine's accepted fit, read by both the emulator
(host/emu/emulator.py: the plant's links, plant/identified.py) and the SIM hub's host (host/served/realsession.py: the IK it drives), so the
two cannot disagree on the mechanism (docs/bringup.md §4.2 Apply). No file: the simulated machine is CAD's.

    uv run python -m host.emu.geomsim export [--store PATH]    REAL's accepted fit (its calibration store) -> core/paths.identified_path()
    uv run python -m host.emu.geomsim show                     what the file holds, or that there is none (CAD)

The file carries the CAD geometry stamp (host/link/calgeom.py `geom_of`) it was fitted against: a rig.json that has changed since is
refused, not silently applied to a different CAD.
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import numpy as np

from core import paths
from core.rig import rig_of
from host.link import calgeom
from host.emu import geomread
from kin import lash as LA
from kin import mech as MK

FORMAT = "sp2.identified/2"  # /2: the store's model (kin/mech.py `identified`): CAD's legs with each crank's zero, and the drives' backlash


def export(store: Path | None = None, out: Path | None = None, rig: dict | None = None) -> dict:
    """The accepted identification of `store` (default: the calibration store) written to `out` (default: paths.identified_path()).
    ValueError if the store holds no accepted fit: nothing is written then, so an earlier file is not replaced by a rejected one."""
    src = Path(store) if store is not None else paths.calibration_path()
    doc = json.loads(src.read_text(encoding="utf-8"))
    if not geomread.accepted(doc):
        raise ValueError(f"{src}: no accepted geometric identification (host/cal/geomstore.py): nothing exported")
    lash = geomread.lash(doc)  # (None: the store fits no backlash)
    rec = {"format": FORMAT, "names": list(MK.NAMES), "legs": geomread.legs(doc).tolist(),
           "lash": None if lash is None else lash.tolist(), "lash_band": LA.BAND,
           "stamp": calgeom.geom_of(rig if rig is not None else rig_of()),  # the CAD rig the fit ran against (geomfit reads rig_of())
           "source": {"store": str(src), "rev": doc.get("rev"), "at": doc[geomread.FIT].get("at"), "exported": time.strftime("%Y-%m-%dT%H:%M:%S")}}
    dst = Path(out) if out is not None else paths.identified_path()
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_suffix(".tmp")
    tmp.write_text(json.dumps(rec, indent=1), encoding="utf-8")
    tmp.replace(dst)
    return rec


def load(rig: dict, path: Path | None = None) -> dict | None:
    """{"legs": the identified legs (66, kin/mech.py), "source": where they came from} of the file at `path` (default: paths.identified_path()),
    or None if there is none. `rig` is CAD's rig.json: refused (ValueError) if the file was fitted against another geometry, or is not a
    file of this format."""
    dst = Path(path) if path is not None else paths.identified_path()
    if not dst.exists():
        return None
    rec = json.loads(dst.read_text(encoding="utf-8"))
    if rec.get("format") != FORMAT or rec.get("names") != list(MK.NAMES) or len(rec.get("legs", [])) != 6 * MK.NL:
        raise ValueError(f"{dst}: not an identified-legs file of format {FORMAT} for this code's leg table (export again)")
    now = calgeom.geom_of(rig)
    if rec.get("stamp") != now:
        raise ValueError(f"{dst}: fitted against another rig.json geometry (refit or re-export from the store that matches the CAD)")
    if rec["lash"] is not None and (rec.get("lash_band") != LA.BAND or len(rec["lash"]) != 6):
        raise ValueError(f"{dst}: backlash fitted with another band (refit)")
    if rec["lash"] is not None and not np.all(np.asarray(rec["lash"], float) >= 0):
        raise ValueError(f"{dst}: a negative backlash (kin/lash.py offsets assume beta >= 0): refit")
    return {"legs": np.array(rec["legs"], float),
            "lash": None if rec["lash"] is None else np.array(rec["lash"], float), "source": rec["source"]}


def load_or_refuse(rig: dict, path: Path | None = None) -> dict | None:
    """`load`, with the refusal said as what to do: the emulator and the SIM hub both start from this (a refused file stops the start, it is not CAD)."""
    try:
        return load(rig, path)
    except ValueError as e:
        raise ValueError(f"the identified legs refused, so the simulated machine will not start: {e}. Re-export from the store "
                         "(uv run python -m host.emu.geomsim export), or delete the file to run CAD (--geometry cad)") from e


def sections(ident: dict) -> dict:
    """The identification as the store's sections (host/emu/geomread.py `legs`, `names`) for a host to apply (host/rules/applied.py `geom`)."""
    mech = {"legs": np.asarray(ident["legs"], float).tolist(), "names": list(MK.NAMES)}
    if ident.get("lash") is not None:
        mech |= {"lash": np.asarray(ident["lash"], float).tolist(), "lash_band": LA.BAND}
    return {geomread.MECH: mech, geomread.FIT: {"at": ident["source"].get("at"), "recs": [], "held_out": {}, "cad": {}, "file": str(paths.identified_path())}}


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    ex = sub.add_parser("export", help="REAL's accepted identification -> the identified-legs file")
    ex.add_argument("--store", type=Path, default=None, help="the calibration store (default: the one the real machine reads)")
    sub.add_parser("show", help="what the identified-legs file holds")
    a = ap.parse_args(argv)
    if a.cmd == "export":
        rec = export(a.store)
        print(f"exported {paths.identified_path()} from {rec['source']['store']} (rev {rec['source']['rev']}, fit at {rec['source']['at']})")
    else:
        ident = load(rig_of())
        if ident is None:
            print(f"no identified legs at {paths.identified_path()}: CAD")
        else:
            print(f"identified legs: {paths.identified_path()} (from {ident['source']['store']}, fit at {ident['source']['at']})")
            print(f"  largest deviation per entry: {np.abs(ident['legs']).max():.4g} (mm, rad)")


if __name__ == "__main__":
    main()
