"""The pages' geometry questions, answered by space/ (host/server.py routes):
the collision report at a pose, one joint turned alone, the heat field. The
pages only draw what comes back (CLAUDE.md: control lives in the host, the
pages render), so the browser runs no collider.

  GET  /api/inspect          {margin, zone, limits, stale}: what the reports assume
  POST /api/report  {pose}   space/report.py Inspector.report (the target's own IK)
  POST /api/joint   {leg, joint, qDeg}   Inspector.joint (with the swept state)
  POST /api/heat    {pose}   space/heat.py: the parts' signed distances near what they meet

One Inspector (its collider's meshes, ~1 s to build) serves every page, its
questions one at a time on a worker thread: the event loop (the live session's
frames) never waits on a query. Only this computer's pages are answered
(host/server.py _local).
"""

from __future__ import annotations

import asyncio
import json
import math
import threading

from aiohttp import web

INSPECTOR = web.AppKey("inspector", object)


class Answers:
    def __init__(self):
        self._inspector, self._heat = None, None
        self._lock = threading.Lock()

    def _get(self):
        if self._inspector is None:
            from space.heat import Heat  # noqa: PLC0415 — the meshes load on the first question
            from space.report import Inspector  # noqa: PLC0415
            self._inspector = Inspector()
            self._heat = Heat(self._inspector)
        return self._inspector, self._heat

    def ask(self, what: str, body: dict):
        with self._lock:
            ins, heat = self._get()
            if what == "inspect":
                return ins.hello()
            if what == "report":
                return ins.report(_pose(body))
            if what == "joint":
                return ins.joint(int(body["leg"]), str(body["joint"]), _number(body["qDeg"], "qDeg"))
            if what == "heat":
                return heat.field(_pose(body))
            raise ValueError(f"no question {what}")


def _number(x, name: str) -> float:
    if isinstance(x, bool) or not isinstance(x, (int, float)) or not math.isfinite(x):
        raise ValueError(f"{name} {x!r} is not a finite number")
    return float(x)


def _pose(body: dict) -> list:
    pose = body.get("pose")
    if not isinstance(pose, list) or len(pose) != 6:
        raise ValueError(f"pose {pose!r}: want [x, y, z, roll, pitch, yaw] (mm, deg)")
    return [_number(x, "pose") for x in pose]


def handler(what: str, local):
    async def handle(request: web.Request) -> web.Response:
        if why := local(request):
            raise web.HTTPForbidden(text=f"/api/{what}: {why}")
        try:
            body = {} if request.method == "GET" else await request.json()
            if not isinstance(body, dict):
                raise ValueError("want a JSON object")
            out = await asyncio.get_running_loop().run_in_executor(None, request.app[INSPECTOR].ask, what, body)
        except (ValueError, KeyError, TypeError) as e:  # the page's question, not the host, is wrong
            return web.json_response({"error": f"{type(e).__name__}: {e}"}, status=400)
        return web.Response(text=json.dumps(out, allow_nan=False), content_type="application/json")
    return handle


def add_routes(app: web.Application, local) -> None:
    app[INSPECTOR] = Answers()
    app.router.add_get("/api/inspect", handler("inspect", local))
    for what in ("report", "joint", "heat"):
        app.router.add_post(f"/api/{what}", handler(what, local))
