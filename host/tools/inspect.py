"""The pages' geometry questions, answered by space/ (host/server.py routes):
the collision report at a pose, one joint turned alone, the heat field. The
pages only draw what comes back (CLAUDE.md: control lives in the host, the
pages render), so the browser runs no collider.

  GET  /api/inspect          {margin, zone, limits, stale}: what the reports assume
  POST /api/report  {pose}   space/report.py Inspector.report (the target's own IK)
  POST /api/joint   {leg, joint, qDeg}   Inspector.joint (with the swept state)
  POST /api/heat    {pose}   space/heat.py: the parts' signed distances near what they meet

One Inspector (its collider's meshes, ~1 s to build) serves every page, its
questions one at a time in a worker process (host/base/worker.py, started at the
first question): coal holds the GIL through every query (30–115 ms a report,
~1 s the first), and on a thread of the server it slowed the live session's
thread on every slider release (the Collision card checks each by default);
the event loop never waits on a query either. It is built anew when the assets it read
change (space/scene.py stamp: npm run build, limits, space while serving).
Who may ask is the server's (hwc.serve.access: every request). A malformed
question is refused (400 {error}); anything else that fails is the host's
(500 {error}, its traceback in the server's log).
"""

from __future__ import annotations

import logging
import asyncio
import json
import threading
import traceback
from collections.abc import Callable
from typing import TYPE_CHECKING

from host import jsonlog
from aiohttp import web
from host.base.poseio import body_pose, number
from host.base.refused import Refused  # the one refusal (host/base/refused.py)
from host.base.worker import Worker  # (host.base is a leaf: the worker's process is started on the first question, not at this import)

if TYPE_CHECKING:  # the meshes load on the first question: the imports at its use
    from space.heat import Heat
    from space.report import Inspector


class Failed(RuntimeError):
    """The host's failure, said in the worker (its traceback in the server's log): 500."""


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
            from space.report import Inspector  # lazy: defers coal/numba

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


class Remote:
    """The server's side: questions to the Answers' worker (started at the first one)."""

    def __init__(self):
        self.worker: Worker | None = None
        self._lock = threading.Lock()

    def ask(self, what: str, body: dict):
        with self._lock:
            if self.worker is None:
                self.worker = Worker("host.tools.inspect:Served")
        out = self.worker.call("ask", what, body).result()
        if "refused" in out:
            raise Refused(out["refused"])
        if "failed" in out:
            raise Failed(out["failed"])
        return out["ok"]

    def close(self) -> None:
        if self.worker is not None:
            self.worker.close()


INSPECTOR = web.AppKey("inspector", Remote)


def handler(what: str, answer):
    """/api/<what>: answer(app, body) on a worker thread, as JSON; a refused
    question (not JSON, not an object, Refused) is the page's: 400 {error}."""

    async def handle(request: web.Request) -> web.Response:
        try:
            try:
                body = {} if request.method == "GET" else await request.json()
            except json.JSONDecodeError as e:  # the body (an asset read half-written is the host's: 500)
                raise Refused(f"not JSON: {e}") from None
            if not isinstance(body, dict):
                raise Refused("want a JSON object")
            out = await asyncio.get_running_loop().run_in_executor(None, answer, request.app, body)
        except Refused as e:  # the page's question, not the host, is wrong
            return web.json_response({"error": str(e)}, status=400)
        except web.HTTPException:  # aiohttp's own answer (a body too large: 413)
            raise
        except Exception as e:  # noqa: BLE001 the host's: the page is told why, the log gets the trace
            traceback.print_exc()
            return web.json_response({"error": str(e) if isinstance(e, Failed) else f"{type(e).__name__}: {e}"}, status=500)
        return web.Response(text=json.dumps(out, allow_nan=False), content_type="application/json")

    return handle


async def _close(app: web.Application) -> None:
    await asyncio.get_running_loop().run_in_executor(None, app[INSPECTOR].close)


async def _warm(app: web.Application) -> None:
    """The worker started with the server and its collision meshes built by one question, in the background (the server serves
    meanwhile): on a cold hub the first target check took 5.80 s, the next ones 0.015 s (felix 11-30; host/served/realwarm.py)."""

    def first() -> None:
        try:
            app[INSPECTOR].ask("report", {"pose": [0.0] * 6})
        except Exception as e:  # noqa: BLE001 a warm-up only: the first question builds it, and says why it cannot
            jsonlog.event(
                logging.getLogger(__name__),
                logging.WARNING,
                "warmup_not_built",
                f"warm-up: the inspect worker not built ({type(e).__name__}: {e}); the first question builds it",
            )

    asyncio.get_running_loop().run_in_executor(None, first)


def handlers(app: web.Application) -> dict[tuple[str, str], Callable]:
    """The geometry questions' (path, method) -> handler (host/server.py registers them); the worker and its hooks are this app's."""
    app[INSPECTOR] = Remote()
    app.on_startup.append(_warm)
    app.on_cleanup.append(_close)
    ask = lambda what: lambda a, body: a[INSPECTOR].ask(what, body)
    return {
        ("/api/inspect", "GET"): handler("inspect", ask("inspect")),
        **{(f"/api/{what}", "POST"): handler(what, ask(what)) for what in ("report", "joint", "heat")},
    }
