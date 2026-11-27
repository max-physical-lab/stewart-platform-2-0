"""The board's backing: a rigid disc that lies on the plate's top over the 18 M3 screw heads that hold the six top seats
(docs/mechanism.md: 3 × M3 per seat, through the plate from above). The printed board is glued under it, face down on the plate.

**Located by a hole and a slot.** A re-home is only as good as the board going back where it was (vision/target.py): in the
sim (`ident.boardhome`, 71 corners seen) a remount off by ±0.25 mm costs up to 0.62° of crank, ±0.5 mm 1.2°. Eighteen tight holes
cannot do it: the screws sit ±0.3 mm in their Ø3.6 holes, so the heads are not where the CAD has them and a disc with 18 tight
holes jams. So, the textbook way: one tight round hole on one head (LOCATE: where), one tight slot on a head of another seat
group pointing at the first (ORIENT: the turn, free along its length so the heads' scatter does not bind), every other hole
clear. What repeats is the fit (`fit`, ~0.05 mm for a laser cut), not where the heads are. A socket head (cylinder) locates; a
button head (dome) does not: use socket heads at LOCATE and ORIENT.

Geometry from rig.json only (CLAUDE.md rule 7): holes = `legs[i].plate_holes`, the disc = the plate's `radius` less RIM.
Seen from the camera at home (docs/process/113) the seats hide 10 of the board's 88 corners, all within HIDDEN_MM of a seat hole.

    uv run python -m vision.backing [-o DIR] [--head 5.5] [--fit 0.05]
        backing.pdf: the 1:1 cut drawing (twin/drawing.py's frame and format, vision/cutpdf.py)
        sheet.pdf:   the target on A4 landscape at 1:1, with the paper's cut lines (clear of every head)
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np

from balance.plant import ASSETS

from .target import Target

RIM = 2.5  # mm inside the plate's edge (the board's corner markers reach r 135.5)
HEAD_D = 5.5  # mm: an M3 socket head (ISO 4762); measure yours with calipers and pass --head
FIT = 0.05  # mm over the head at LOCATE and ORIENT (a laser cut's kerf repeats to about this)
CLEAR = 1.5  # mm over the head elsewhere: the screws' ±0.3 mm scatter in their Ø3.6 holes, twice, and margin
PAPER = 2.5  # mm over the head: the paper's holes (it locates nothing)
SLOT_FREE = 2.0  # mm of play along the slot (the two heads' distance scatters by up to ~0.6)
HIDDEN_MM = 20.5  # corners this close to a seat's hole are behind the seat in the home view (10 of 88; docs/process/113)
WEB_MIN = 2.0  # mm between two cuts or a cut and the rim (twin/drawing.py MIN_WEB)


def holes(rig: dict) -> np.ndarray:
    """(18, 2) plate-frame mm of the seats' screw holes, legs in order, three each."""
    c = np.asarray(rig["platform"]["center"], float)
    return np.array([np.asarray(h, float)[:2] - c[:2] for leg in rig["legs"] for h in leg["plate_holes"]])


def anchors(rig: dict) -> tuple[int, int]:
    """(LOCATE, ORIENT) indices into `holes`: leg 0's innermost hole, and the innermost hole of another leg farthest from it
    (the longest lever on the turn)."""
    h = holes(rig)
    r = np.hypot(h[:, 0], h[:, 1])
    inner = [3 * i + int(np.argmin(r[3 * i:3 * i + 3])) for i in range(len(h) // 3)]
    a = inner[0]
    return a, max(inner[1:], key=lambda i: float(np.linalg.norm(h[i] - h[a])))


def profile(rig: dict, head: float = HEAD_D, fit: float = FIT, rim: float = RIM) -> dict:
    """{"outline": [0, 0, R], "holes": [[x, y, r]] (LOCATE first, then the clear ones), "slots": [[x, y, w, length, ang]]}."""
    h, (a, b) = holes(rig), anchors(rig)
    R = float(rig["platform"]["radius"]) - rim
    d = h[b] - h[a]
    clear = head + CLEAR
    prof = {"outline": [0.0, 0.0, R],
            "holes": [[*h[a].tolist(), (head + fit) / 2]] + [[*h[i].tolist(), clear / 2] for i in range(len(h)) if i not in (a, b)],
            "slots": [[*h[b].tolist(), head + fit, head + fit + SLOT_FREE, float(np.arctan2(d[1], d[0]))]]}
    gap = np.linalg.norm(h[:, None] - h[None], axis=2) + np.eye(len(h)) * 1e9
    web = min(gap.min() - clear, R - np.hypot(h[:, 0], h[:, 1]).max() - (clear + SLOT_FREE) / 2)
    if web < WEB_MIN:
        raise ValueError(f"backing: {web:.2f} mm of web (< {WEB_MIN}): the heads too big or the rim too wide")
    return prof


def paper_cuts(rig: dict, head: float = HEAD_D, rim: float = RIM) -> list:
    """The paper's cut circles [x, y, r] (plate frame): every head cleared, and the disc's outline."""
    R = float(rig["platform"]["radius"]) - rim
    return [[float(x), float(y), (head + PAPER) / 2] for x, y in holes(rig)] + [[0.0, 0.0, R]]


def hidden(rig: dict, local: np.ndarray) -> np.ndarray:
    """(n,) bool: corners (plate frame) behind a seat in the home view."""
    h = holes(rig)
    return np.linalg.norm(local[:, None, :2] - h[None], axis=2).min(1) < HIDDEN_MM


def sheet_pdf(target: Target, cuts: list, path: Path, dpi: int = 300) -> None:
    """The target sheet with cut lines, on an A4 landscape page at 1:1 (print at "actual size")."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    from .target import sheet
    img = sheet(target, dpi, cuts=cuts)
    w_mm, h_mm = img.shape[1] / dpi * 25.4, img.shape[0] / dpi * 25.4
    page = (297.0, 210.0)
    if w_mm > page[0] - 8 or h_mm > page[1] - 8:
        raise ValueError(f"sheet {w_mm:.0f} x {h_mm:.0f} mm does not fit A4 with 4 mm printer margins")
    fig = plt.figure(figsize=(page[0] / 25.4, page[1] / 25.4))
    ax = fig.add_axes((((page[0] - w_mm) / 2) / page[0], ((page[1] - h_mm) / 2) / page[1], w_mm / page[0], h_mm / page[1]))
    ax.imshow(img, cmap="gray", vmin=0, vmax=255, interpolation="none")
    ax.set_axis_off()
    fig.savefig(path, dpi=dpi)
    plt.close(fig)


def main() -> None:
    from .cutpdf import pdf
    ap = argparse.ArgumentParser(description="Write the board's backing cut drawing and the cut-marked sheet (vision/backing.py).")
    ap.add_argument("-o", "--out", type=Path, default=Path("design/out/board"))
    ap.add_argument("--head", type=float, default=HEAD_D, help="the M3 heads' Ø, mm (measured)")
    ap.add_argument("--fit", type=float, default=FIT, help="mm over the head at the locating hole and slot")
    ap.add_argument("--square", type=float, default=Target.square, help="the target's square, mm")
    a = ap.parse_args()
    rig = json.loads((ASSETS / "rig.json").read_text())
    prof = profile(rig, a.head, a.fit)
    a.out.mkdir(parents=True, exist_ok=True)
    (a.out / "backing.pdf").write_bytes(pdf(prof["holes"], prof["slots"], prof["outline"]))
    sheet_pdf(Target(square=a.square, marker=0.75 * a.square), paper_cuts(rig, a.head), a.out / "sheet.pdf")
    loc, sl = prof["holes"][0], prof["slots"][0]
    print(f"{a.out}/backing.pdf: Ø{2 * prof['outline'][2]:g} disc; locating hole Ø{2 * loc[2]:g} at ({loc[0]:.1f}, {loc[1]:.1f}), "
          f"slot {sl[2]:g} x {sl[3]:g} at ({sl[0]:.1f}, {sl[1]:.1f}), {len(prof['holes']) - 1} clear holes Ø{a.head + CLEAR:g}\n"
          f"{a.out}/sheet.pdf: A4 landscape, 1:1, the paper's cut lines (Ø{a.head + PAPER:g} at every head)")


if __name__ == "__main__":
    main()
