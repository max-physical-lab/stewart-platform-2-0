"""STEP assembly -> flat list of located solids with stable ids.

Each solid is one renderable/classifiable unit. The id encodes the
child-index path through the assembly tree (instances of the same product
share a label, so labels alone are not unique) plus the solid index.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from build123d import Shape, Solid, import_step


@dataclass(frozen=True, eq=False)  # identity hash: dict keys
class Part:
    id: str  # e.g. "0-3-1#2": child indices below the root, then solid index
    path: tuple[str, ...]  # human-readable labels along the tree
    solid: Solid  # already in world coordinates (mm)
    color: tuple[float, float, float] | None


def _rgb(shape: Shape) -> tuple[float, float, float] | None:
    c = getattr(shape, "color", None)
    if c is None:
        return None
    r, g, b, _ = tuple(c)
    return (round(r, 3), round(g, 3), round(b, 3))


def _walk(shape: Shape, idx: tuple[int, ...], path: tuple[str, ...],
          color, out: list[Part]) -> None:
    color = _rgb(shape) or color
    kids = list(getattr(shape, "children", ()) or ())
    if kids:
        for i, k in enumerate(kids):
            _walk(k, idx + (i,), path + (k.label or "?",), color, out)
        return
    for j, s in enumerate(shape.solids()):
        pid = "-".join(map(str, idx)) + f"#{j}"
        out.append(Part(pid, path, s, _rgb(s) or color))


def load_parts(step: Path) -> list[Part]:
    root = import_step(str(step))
    out: list[Part] = []
    # import_step wraps everything in a "root" compound; skip it in labels.
    _walk(root, (), (), None, out)
    if not out:
        raise ValueError(f"no solids in {step}")
    return out
