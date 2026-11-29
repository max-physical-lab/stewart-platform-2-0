"""P3.4: import a skip-baseline.json (felix's ident/skipwatch.py output, the one the bench's skip watch uses today) into the calibration store.

    uv run python tools/visionimport.py <skip-baseline.json> [--calib PATH]

Report-only on the source (D7): the file is read, hashed before and after, and never moved or changed. Written through CalStore only
(actor import:skip-baseline): `lens` (quality warn, rec imported:skip-baseline) from the file's intr; `board.model` from cam, board,
rod_mm, rms_px, stills, with basis {"rev": null, "imported": true}, stale "imported: basis unknown", and twin_suspect from the board's
yaw (felix's file: −120.4°, so true).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from pathlib import Path


def sha_file(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def main(argv: list[str] | None = None) -> int:
    from host.calstore import CalStore  # noqa: PLC0415 (the store is the host's one writer)
    from vision.intrinsics import Intrinsics  # noqa: PLC0415

    from ident import boardstore as BS  # noqa: PLC0415

    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    ap.add_argument("source", type=Path, help="skip-baseline.json (read only)")
    ap.add_argument("--calib", type=Path, default=None, help="the calibration store (default: the host's calibration file)")
    a = ap.parse_args(argv)
    before = sha_file(a.source)
    src = json.loads(a.source.read_text())
    now = time.strftime("%Y-%m-%dT%H:%M:%S")
    intr = Intrinsics.from_json(src["intr"])
    lens = {**BS.lens_section(intr, "imported:skip-baseline", now), "quality": "warn"}  # imported: never "good" on its own word
    board = list(src["board"])
    model = {"cam": src["cam"], "board": board, "rod_mm": src["rod_mm"], "rms_px": src["rms_px"], "stills": src["stills"],
             "recs": ["imported:skip-baseline"], "lens_sha": lens["sha"], "rig_sha": None,
             "basis": {"rev": None, "imported": True}, "twin_suspect": BS.twin_suspect(board[2]),
             "stale": "imported: basis unknown", "at": now}
    store = CalStore(a.calib)

    def write(d: dict) -> None:
        BS.set_lens(d, lens, {"status": "imported", "at": now, "source": a.source.name})
        BS.set_model(d, model, {"status": "imported", "at": now, "source": a.source.name})

    store.update(BS.ACTOR["import"], f"import {a.source.name}", write, create=not store.path.exists())
    if sha_file(a.source) != before:
        raise SystemExit(f"{a.source}: changed while it was imported (report-only: the source must not change)")
    print(f"imported {a.source.name} -> {store.path} rev {store.rev()}: lens {lens['quality']}, "
          f"board.model twin_suspect {model['twin_suspect']} (yaw {board[2]:.3f}°), source unchanged (sha {before[:12]})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
