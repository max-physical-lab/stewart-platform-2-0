"""A 1:1 cut drawing of circles and obround slots, in twin/drawing.py's format (thin closed paths, no text, square page, the
plate drawing's frame and turn, inner cuts before the outline) so the factory that cuts the plate cuts this the same way.
twin/drawing.py draws circles only and is in the stamped closure (CLAUDE.md), so the slot lives here."""

from __future__ import annotations

from itertools import pairwise

import numpy as np

from twin.drawing import LINE, MARGIN, PT, ROTATE_DEG

ARC_STEP = np.pi / 4  # one cubic Bézier per 45° (twin/drawing.py ARCS = 8 a circle)


def _arc(cx: float, cy: float, r: float, a0: float, a1: float, first: bool) -> list[str]:
    """PDF ops of the arc a0 -> a1 (rad, ccw if a1 > a0), split into Béziers of ≤ 45°."""
    n = max(1, int(np.ceil(abs(a1 - a0) / ARC_STEP - 1e-9)))
    th = np.linspace(a0, a1, n + 1)
    k = 4 / 3 * np.tan((a1 - a0) / n / 4) * r

    def pt(a: float, d: float = 0.0) -> tuple:
        return cx + r * np.cos(a) - d * np.sin(a), cy + r * np.sin(a) + d * np.cos(a)

    ops = [f"{pt(a0)[0] * PT:.4f} {pt(a0)[1] * PT:.4f} {'m' if first else 'l'}"]
    for b0, b1 in pairwise(th):
        ops.append(" ".join(f"{v * PT:.4f}" for v in (*pt(b0, k), *pt(b1, -k), *pt(b1))) + " c")
    return ops


def circle(x: float, y: float, r: float) -> list[str]:
    return [*_arc(x, y, r, 0.0, 2 * np.pi, True), "h S"]


def slot(x: float, y: float, w: float, length: float, ang: float) -> list[str]:
    """An obround of width w and overall length `length` centered at (x, y), its long axis at ang (rad)."""
    h = (length - w) / 2
    u = np.array([np.cos(ang), np.sin(ang)])
    ax, ay = float(x + h * u[0]), float(y + h * u[1])
    bx, by = float(x - h * u[0]), float(y - h * u[1])
    return [*_arc(ax, ay, w / 2, ang - np.pi / 2, ang + np.pi / 2, True), *_arc(bx, by, w / 2, ang + np.pi / 2, ang + 1.5 * np.pi, False),
            "h S"]


def pdf(circles: list, slots: list, outline: list, rotate: float = ROTATE_DEG, margin: float = MARGIN) -> bytes:
    """circles [[x, y, r]], slots [[x, y, w, length, ang rad]], outline [x, y, R] (plate frame, mm): one page, 1:1, the outline's
    center at the page's, turned by `rotate` deg like the plate drawing; cut order circles, slots, outline."""
    a = np.radians(rotate)
    rot = np.array([[np.cos(a), -np.sin(a)], [np.sin(a), np.cos(a)]])
    c0 = np.array(outline[:2], float)
    side = 2 * (outline[2] + margin)

    def at(x, y) -> tuple[float, float]:
        u = rot @ (np.array([x, y], float) - c0) + side / 2
        return float(u[0]), float(u[1])

    ops = [f"{LINE * PT:.6f} w"]
    for x, y, r in circles:
        u, v = at(x, y)
        ops += circle(u, v, r)
    for x, y, w, length, ang in slots:
        u, v = at(x, y)
        ops += slot(u, v, w, length, ang + a)
    u, v = at(outline[0], outline[1])
    ops += circle(u, v, outline[2])
    body = "\n".join(ops).encode()
    s = f"{side * PT:.4f}"
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {s} {s}] /Contents 4 0 R /Resources << >> >>".encode(),
            b"<< /Length %d >>\nstream\n%s\nendstream" % (len(body), body)]
    out, offsets = bytearray(b"%PDF-1.4\n"), []
    for i, o in enumerate(objs, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (i, o)
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    out += b"".join(b"%010d 00000 n \n" % o for o in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, xref)
    return bytes(out)
