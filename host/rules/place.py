"""Where the machine is at a pose, solved on the host: the pages run no IK
(CLAUDE.md rule 6), they compose each leg's forward chain from the joint
vector that comes back (web/shared/kin/placement.js jointState).

  POST /api/place {pose, from?}   {ok, joints, failed, why}

pose: [x, y, z mm, roll, pitch, yaw deg] about pose 0. joints: 6×6 rad,
[leg][A, Rc, R1, Rr, R2, R3] (rig JSON's chain), the IK solution at pose
(space/tracked_platform.py Platform.solve: every crank on its pose-0 branch, the
gimbals nearest the previous q, a step that would jump a joint halved), at
full precision (the agent page's screenshots close exactly); on failure (ok
false) the joints it started from, `failed` the legs that failed on the way
(out of reach there, or a jump to another branch) and `why`.

Branch tracking without state on the host: `from` is the page's last
answer, {pose, joints}, and the walk starts there (Platform.restore), so a
sequence of calls is continuous (the control page's slider ghost asks so: web/control/target.js);
without `from` it starts at pose 0 on the home branch. The host keeps no
per-page state (nothing to expire, any number of pages or tabs, a server
restart loses nothing), and a bad `from` cannot make a wrong answer: the
crank branch is kept by name and every answer is checked to close, so
`from` only picks which closing gimbal solution is nearest (joints that
are not the pose's own make the walk jump: refused). One Platform (built
anew when rig JSON changes) answers every request under a lock: ~10 µs a
solve, ~0.1 ms with the request's JSON (the HTTP round trip is the cost).
"""

from __future__ import annotations

import threading

import numpy as np
from aiohttp import web


from host.base.poseio import body_pose, number
from host.base.refused import Refused
from core import paths
from core.rig import rig_of

PLACER = web.AppKey("placer", object)


class Placer:
    def __init__(self):
        self._platform, self._built = None, None
        self._lock = threading.Lock()

    def _get(self):
        from space.tracked_platform import Platform  # lazy: defers numba

        st = paths.rig_json().stat()  # the cache key only; the content is read by rig_of
        now = st.st_mtime_ns, st.st_size, st.st_ino  # the only build product it reads
        if self._platform is None or now != self._built:
            self._platform, self._built = Platform(rig_of()), now
        return self._platform

    def place(self, body: dict) -> dict:
        pose, start = body_pose(body), _from(body.get("from"))
        with self._lock:
            P = self._get()
            if start is None:
                P.reset()
            else:
                P.restore((start[1], start[0]))
            r = P.solve(pose)
        failed = [i for i in range(6) if not r.legs_ok[i]]
        jumped = [i for i in failed if r.jump[i]]
        why = (
            None
            if r.ok
            else "; ".join(
                filter(
                    None,
                    (
                        _legs(sorted(set(failed) - set(jumped)), "out of reach on the way"),
                        _legs(jumped, "would jump to another branch on the way (a singularity between)"),
                    ),
                )
            )
        )
        return {"ok": bool(r.ok), "joints": r.q.tolist(), "failed": failed, "why": why}


def _legs(legs: list, what: str) -> str | None:
    if not legs:
        return None
    return f"{'legs' if len(legs) > 1 else 'leg'} {', '.join(map(str, legs))} {what}"


def _from(x) -> tuple[np.ndarray, np.ndarray] | None:
    """(pose 6, joints 6×6) of a page's last answer, or None."""
    if x is None:
        return None
    if not isinstance(x, dict):
        raise Refused(f"from {x!r}: want {{pose, joints}}, the last answer's")
    try:
        pose = body_pose(x)
    except Refused as e:
        raise Refused(f"from.{e}") from None
    q = x.get("joints")
    if not isinstance(q, list) or len(q) != 6 or not all(isinstance(r, list) and len(r) == 6 for r in q):
        raise Refused(f"from.joints {q!r}: want 6×6 rad, [leg][A, Rc, R1, Rr, R2, R3]")
    return np.array(pose, float), np.array([[number(v, "from.joints") for v in r] for r in q], float)


def add_routes(app: web.Application) -> None:
    app[PLACER] = Placer()
