"""The geometric identification's per-still evaluation (geomfit's scorecard inputs): each still's pose from the camera alone, its crank error
through the fitted IK, and the error it makes in the crank tip and the plate. Own module so geomfit's fit stays under 500 lines (CLAUDE.md
rule 2)."""

from __future__ import annotations

import numpy as np

from host.cal import geomsolve as ID
from kin.lash import crank_ik


def views(prob: ID.Problem, values: dict, stills: list) -> dict:
    """Per still of `stills`: its pose from the camera alone (mm, deg), its crank error (deg, 6: that pose through the fitted IK less what
    the encoders read), the crank tip's displacement it is (mm, 6: the error ball's quantity, space/error.py), and the plate pose error it
    makes (the encoders' pose less the camera's: J^-1 e, mm and deg)."""
    ik = prob.ik(values)
    out: dict[str, list] = {"pose": [], "crank_deg": [], "tip_mm": [], "plate_mm": [], "plate_deg": []}
    for s in stills:
        q, pose = ID.camera_view(prob, values, "board", s.obs["board"])
        e = q - ID.q_of(values, s)
        dx = np.linalg.solve(ik.jacobian(pose), e)
        for k, v in (
            ("pose", pose),
            ("crank_deg", np.degrees(e)),
            ("tip_mm", np.abs(e) * crank_ik(ik).c),
            ("plate_mm", np.linalg.norm(dx[:3])),
            ("plate_deg", np.linalg.norm(dx[3:])),
        ):
            out[k].append(np.atleast_1d(v))
    return {k: np.array(v, float) if v else np.zeros((0, 1)) for k, v in out.items()}


def held_views(prob: ID.Problem, values: dict, stills: list, rows: list[dict]) -> dict:
    """`views` of the held-out stills. A batch the mechanism cannot place is refused naming its records (#917): the bare IK error names none.
    (In its own function, not fit's: fit's complexity is gated.)"""
    try:
        return views(prob, values, stills)
    except ValueError as e:
        if bad := unreachable_views(prob, values, stills, rows):
            raise ValueError(f"geomfit: held-out poses out of reach for {'; '.join(bad)} (the camera's view of the board): refit without them") from e
        raise


def unreachable_views(prob: ID.Problem, values: dict, stills: list, rows: list[dict]) -> list[str]:
    """The records (name, rev, frame) whose stills `views` cannot place in the mechanism's reach. Called only after the batch failed, so the
    refusal can name them (#917)."""
    bad = []
    for s, r in zip(stills, rows, strict=True):  # (one still per row: the caller's lists)
        try:
            views(prob, values, [s])
        except ValueError:
            bad.append(f"{r['rec']} (rev {r.get('rev')}, frame {s.frame})")
    return list(dict.fromkeys(bad))
