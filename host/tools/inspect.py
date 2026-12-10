"""The pages' geometry questions, answered by space/ (host/server.py routes):
the collision report at a pose, one joint turned alone, the heat field. The
pages only draw what comes back (CLAUDE.md: control lives in the host, the
pages render), so the browser runs no collider.

  GET  /api/inspect          {margin, zone, limits, stale}: what the reports assume
  POST /api/report  {pose}   space/report.py Inspector.report (the target's own IK)
  POST /api/joint   {leg, joint, qDeg}   Inspector.joint (with the swept state)
  POST /api/heat    {pose}   space/heat.py: the parts' signed distances near what they meet

One Inspector (its collider's meshes) serves every page, its
questions one at a time in a worker process (host/base/worker.py). The process
is for the heat field: space/heat.py holds the GIL ~16 ms a call (beside the live
tick on a thread of the server its p99.9 went from 0.2 to 16 ms, measured on oscar
12-10; a report alone stays at 0.7 ms). The event loop never waits on a query either.
The worker is lazy: no process until the first question, and it ends after
IDLE_S with none (~295 MB held while it lives, oscar 12-10; the same Inspector
in-process held ~98 MB more than the hub alone); the next question starts it again
and pays START_S. It is built anew when the assets it read
change (space/scene.py stamp: npm run build, limits, space while serving).
Who may ask is the server's (hwc.serve.access: every request). A malformed
question is refused (400 {error}); anything else that fails is the host's
(500 {error}, its traceback in the server's log).
"""

from __future__ import annotations

import asyncio
import json
import threading
import traceback
from collections.abc import Callable
from typing import TYPE_CHECKING

from aiohttp import web
from host.base.poseio import body_pose, number
from host.base.refused import Refused  # the one refusal (host/base/refused.py)
from host.base.worker import Worker, idle_after  # (host.base is a leaf: the worker's process is started on the first question, not at this import)

START_S = 5.0  # s: the first question's latency on a cold child (spawn, imports, the collider's meshes, the first report): 4.85 s measured (oscar, 12-07)
IDLE_S = idle_after(START_S)  # s: a child is kept this long after its last question (host/base/worker.py idle_after)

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
    """The server's side: questions to the Answers' worker (a lazy one: its process starts at the first)."""

    def __init__(self):
        self.worker = Worker("host.tools.inspect:Served", idle=IDLE_S)

    def ask(self, what: str, body: dict):
        out = self.worker.call("ask", what, body).result()
        if "refused" in out:
            raise Refused(out["refused"])
        if "failed" in out:
            raise Failed(out["failed"])
        return out["ok"]

    def close(self) -> None:
        self.worker.close()


INSPECTOR = web.AppKey("inspector", Remote)


BIG = 1 << 16  # chars: a longer string is escaped in pieces (json.dumps scans all of it under the GIL: ~6-7 ms for the heat's 5 MB answer, measured 12-10)


def encode(out) -> bytes:
    """json.dumps(out, allow_nan=False).encode(), byte for byte, built in pieces: a long string (the heat's base64) is escaped BIG characters
    at a time and the containers around it piece by piece, so no call holds the GIL for ms beside the live tick."""
    return b"".join(p.encode() for p in _pieces(out))


def _pieces(x):
    if isinstance(x, str) and len(x) > BIG:
        yield '"'
        for i in range(0, len(x), BIG):
            yield json.dumps(x[i : i + BIG], allow_nan=False)[1:-1]  # escapes are per character: the pieces' escapes join to the whole's
        yield '"'
    elif isinstance(x, dict) and _long(x) and all(isinstance(k, str) for k in x):
        yield "{"
        for n, (k, v) in enumerate(x.items()):
            yield (", " if n else "") + json.dumps(k) + ": "
            yield from _pieces(v)
        yield "}"
    elif isinstance(x, list) and _long(x):
        yield "["
        for n, v in enumerate(x):
            if n:
                yield ", "
            yield from _pieces(v)
        yield "]"
    else:
        yield json.dumps(x, allow_nan=False)


def _long(x) -> bool:
    """Does x hold a string of more than BIG characters, at any depth?"""
    if isinstance(x, str):
        return len(x) > BIG
    if isinstance(x, dict):
        return any(_long(v) for v in x.values())
    if isinstance(x, list):
        return any(_long(v) for v in x)
    return False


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
        return web.Response(body=encode(out), content_type="application/json", charset="utf-8")  # encode: json.dumps, in pieces (the GIL)

    return handle


async def _close(app: web.Application) -> None:
    await asyncio.get_running_loop().run_in_executor(None, app[INSPECTOR].close)


def handlers(app: web.Application) -> dict[tuple[str, str], Callable]:
    """The geometry questions' (path, method) -> handler (host/server.py registers them); the worker and its hooks are this app's."""
    app[INSPECTOR] = Remote()
    app.on_cleanup.append(_close)
    ask = lambda what: lambda a, body: a[INSPECTOR].ask(what, body)
    return {
        ("/api/inspect", "GET"): handler("inspect", ask("inspect")),
        **{(f"/api/{what}", "POST"): handler(what, ask(what)) for what in ("report", "joint", "heat")},
    }
