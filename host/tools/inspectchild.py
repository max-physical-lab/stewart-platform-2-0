"""The inspect child's side (host/base/worker.py spawns it, factory host.tools.inspectchild:Served): the geometry questions' Answers, built on
the first question and served one at a time. Nothing here imports the server's aiohttp (host/tools/inspect.py holds the handlers): a child that
loaded it held ~14 MB it never used (measured 12-11, spawned: this module 21 MB, host.tools.inspect 35 MB). The space/ imports stay at their
first use, as before (the meshes load on the first question).
"""

from __future__ import annotations

import threading
import traceback
from typing import TYPE_CHECKING

from host.base.poseio import body_pose, number
from host.base.refused import Refused  # the one refusal (host/base/refused.py)

if TYPE_CHECKING:  # the meshes load on the first question: the imports at its use
    from space.heat import Heat
    from space.report import Inspector


class Answers:
    def __init__(self):
        self._inspector: Inspector | None = None
        self._heat: Heat | None = None
        self._built: tuple | None = None
        self._lock = threading.Lock()

    def _get(self) -> tuple[Inspector, Heat]:
        from space.scene import read_scene, stamp  # the meshes load on the first question

        now = stamp()
        if self._inspector is None or self._heat is None or now != self._built:
            from space.heat import Heat  # lazy: defers numba
            from space.report import Inspector  # lazy: defers numba

            self._inspector = Inspector(read_scene())  # read anew: the process's cache may hold the old
            self._heat, self._built = Heat(self._inspector), now
        return self._inspector, self._heat

    def ask(self, what: str, body: dict):
        pose = body_pose(body) if what in ("report", "heat") else None  # refused before an Inspector is built
        q = number(body.get("qDeg"), "qDeg") if what == "joint" else None
        with self._lock:
            ins, heat = self._get()
            if what == "inspect":
                return ins.hello()
            if what == "report":
                return ins.report(pose)
            if what == "joint":
                leg, joint = body.get("leg"), body.get("joint")
                if isinstance(leg, bool) or not isinstance(leg, int) or not 0 <= leg < len(ins.rig["legs"]):
                    raise Refused(f"leg {leg!r}: an integer 0..{len(ins.rig['legs']) - 1}")
                if not isinstance(joint, str) or joint not in ins.rig["chain"]:
                    raise Refused(f"joint {joint!r}: one of {ins.rig['chain']}")
                assert q is not None  # number above
                return ins.joint(leg, joint, q)
            if what == "heat":
                return heat.field(pose)
            raise Refused(f"no question {what}")


class Served:
    """The worker's state: the Answers, in their own process."""

    def __init__(self):
        self.answers = Answers()

    def ask(self, call, what: str, body: dict) -> dict:
        try:
            return {"ok": self.answers.ask(what, body)}
        except Refused as e:
            return {"refused": str(e)}
        except Exception as e:  # noqa: BLE001 the host's: said to the page, traced in the log
            traceback.print_exc()
            return {"failed": f"{type(e).__name__}: {e}"}
