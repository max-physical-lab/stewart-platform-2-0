"""The `routines` verb on the served machine: `{type: routines, action: compile|get|save|delete|list}`. A generator and its parameters are compiled to a
Routine (host/routines/compile.py) and judged about the machine's home in the certify worker (host/served/certjobs.py routine_compile); the page
sees the result before anything is saved or run, and a saved routine is host/routines/store.py's.

compile does not run on the `real-commands` thread: the handler registers the request and returns, and a compile thread of the page's own
answers later (a page that edits a form asks again at each pause; a command that waited tens of seconds would hold every other command behind it).
It is single-flight per page with a trailing rerun: a compile under way is not interrupted (the worker never cancels it: see below), a newer
request that comes while it runs replaces any older one that waits, both are told `superseded` at once, and the one under way is dropped when it
returns and the newest runs next. At most one compile of work is ever wasted, and a reply is never sent for a request that was told `superseded`.

The worker's cancel is an id high-water mark (host/base/worker.py): cancelling a call fails every queued call below it. So a compile never cancels,
and never reads that mark as its own cancel (its walk is not cancellable); a compile the mark passed while it queued is told `interrupted`
(ask again), not refused as if the parameters were wrong. A compile is waited for while its worker talks (COMPILE_S of silence: stuck); a worker stuck in it is restarted, which fails
only the stuck call and keeps what is queued behind it.

A compile makes a COMPILED routine (host/routines/compiled.py): its table stamped with this hub's conditions (space signature, rig, tick rate, home, caps,
judge) and the verdict of the walk, under an id that covers them all. A Run under the same conditions reads the stamp and walks nothing (else it judges the table again: host/served/realscripts.py), and a
recompile for another setup is another routine (another id), saved beside the first, which is never changed.

Replies follow the cal answer convention (host/calrun/calreads.py): `{type: routines, action, to, id, ok, data}`; a compile that fails is `ok: false` with
`error` (the parameters are the page's to fix: not a refusal). `progress` is told to the asking page only (never a frame: the single certifying
slot is a Go's or a Balance start's). The compiled routines of this hub are kept (CACHE of them) so `save` stores exactly what the page saw, by the id a compile answered with."""

from __future__ import annotations

import logging
import math
import threading
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from core import paths
from host import jsonlog
from host.base import worker
from host.routines import compiled, generators, model, store
from host.routines.model import Routine
from host.safety.accel import A_PLAN
from host.session.policy import CERTIFY_S

from ..safety import certify
from . import routinebook

COMPILE_S = CERTIFY_S  # s a compile's worker may say nothing before it is restarted (worker.CallFuture.answer): its walk tells its progress, so a long one is not cut (#416: a 120 s six-component sweep walked 150 s on felix, 220 s on a loaded oscar)
CACHE = 8  # compiled routines kept, for `save`
_LOG = logging.getLogger("host.served.realroutines")


class Interrupted(ValueError):
    """A compile the worker's cancel mark passed while it waited (a Stop): asked again, not refused as if its parameters were wrong."""


@dataclass(frozen=True)
class Built:
    """A compile's product: the table, its recipe, the generator's round trip and the stamp (host/routines/compiled.py: this hub's conditions and the walk's verdict)."""

    routine: Routine
    recipe: dict
    roundtrip: object
    stamp: compiled.Stamp


@dataclass
class _Run:
    msg: dict
    superseded: bool = False  # told `superseded`: its answer is dropped


@dataclass
class Registry:
    """The compiles of one hub: per page the one under way and the newest that waits, and the routines compiled (newest last)."""

    live: Any  # the hub's RealLive (host/served/reallive.py)
    lock: threading.Lock = field(default_factory=threading.Lock)
    running: dict = field(default_factory=dict)  # page -> _Run
    waiting: dict = field(default_factory=dict)  # page -> the newest request that came while one ran
    cache: OrderedDict = field(default_factory=OrderedDict)  # compiled routine id -> Built

    def say(self, page, msg: dict, action: str, ok: bool, **fields) -> None:
        self.live._out(
            {
                "type": "routines",
                "action": action,
                "to": page,
                "id": msg.get("id"),
                "req": msg.get("req"),
                "ok": ok,
                **fields,
            }
        )

    def _progress(self, page, msg: dict, stage: str, fraction: float | None) -> None:
        """A stage's word, to the asking page only. It has no `id` and no `ok`: it is not the answer host.client ask waits for."""
        try:
            self.live._out(
                {
                    "type": "routines",
                    "action": "progress",
                    "to": page,
                    "req": msg.get("req"),
                    "stage": stage,
                    "fraction": fraction,
                }
            )
        except Exception as e:  # noqa: BLE001 a word of progress lost is not a failed compile
            jsonlog.event(
                _LOG, logging.WARNING, "routine_progress_failed", f"routines progress not sent: {type(e).__name__}: {e}"
            )

    def _tell(self, page, msg: dict, action: str, ok: bool, **fields) -> None:
        """`say` for the compile thread: an emit that raises is logged (the bookkeeping after it must run, or the page's compiles queue for ever)."""
        try:
            self.say(page, msg, action, ok, **fields)
        except Exception as e:  # noqa: BLE001 logged, not raised: the compile thread's bookkeeping must run
            jsonlog.event(
                _LOG, logging.WARNING, "routine_reply_failed", f"routines {action} not sent: {type(e).__name__}: {e}"
            )

    def compile(self, page, msg: dict) -> None:
        gen, params = msg.get("gen"), msg.get("params")
        if not isinstance(gen, str) or not isinstance(params, dict):
            raise ValueError("routines compile: gen (a generator's name) and params (an object)")
        self.live.session.ready()  # (the motion space the check walks, built here if it is not yet)
        with self.lock:
            run = self.running.get(page)
            if run is None:
                self.running[page] = _Run(msg)
                try:
                    threading.Thread(target=self._serve, args=(page,), name="routine compile", daemon=True).start()
                except BaseException:  # (no thread: the page must not be left with a compile that is never served)
                    del self.running[page]
                    raise
                return
            if not run.superseded:
                run.superseded = True
                self._tell(page, run.msg, "superseded", False, error="a newer compile of this page took its place")
            if (old := self.waiting.get(page)) is not None:
                self._tell(page, old, "superseded", False, error="a newer compile of this page took its place")
            self.waiting[page] = msg

    def _serve(self, page) -> None:
        while True:
            run = self.running[page]
            outcome = self._one(page, run)
            with self.lock:
                if (
                    not run.superseded
                ):  # (decided and sent under the lock the supersede takes: no answer follows a `superseded`)
                    self._tell(page, run.msg, *outcome[:2], **outcome[2])
                nxt = self.waiting.pop(page, None)
                if nxt is None:
                    del self.running[page]
                    return
                self.running[page] = _Run(nxt)

    def build(self, gen: str, params: dict, progress=None) -> Built:
        """Generator `gen` with `params` compiled and walked in the certify worker about this hub's home, and stamped with this hub's conditions: the one
        compile (the page's `compile` and the recorders' `saved`, host/calrun/calroutine.py). ValueError: the parameters, a worker that is stuck, or a Stop that
        passed the call while it waited (`Interrupted`)."""
        s = self.live.session
        p = s.ready()[0]
        walks = certify.planner(p.signature)
        rate = s.runner.rate
        f = walks.call("routine_compile", gen, params, np.asarray(p.home, float).tolist(), rate, progress=progress)
        try:
            got = f.answer(COMPILE_S)
        except TimeoutError:
            restarted = not f.done() and walks.running == f.id
            if restarted:
                walks.restart()
            raise ValueError(
                f"not compiled: the certify worker said nothing for {COMPILE_S:g} s ({'stuck in it: restarted' if restarted else 'stuck in the call before it'})"
            ) from None
        except ValueError as e:
            if str(e) == worker.NOT_STARTED:
                raise Interrupted("a Stop passed it while it waited: ask again") from e
            raise
        r = Routine(np.asarray(got["samples"], "<i4"), got["dt_us"])
        stamp = compiled.stamp_of(compiled.conditions(p.signature, rate, p.home), got["check"])
        return Built(r, got["recipe"], got["roundtrip"], stamp)

    def _one(self, page, run: _Run) -> tuple[str, bool, dict]:
        """(action, ok, fields) of one compile: never raises (the compile thread must reach its bookkeeping)."""
        msg = run.msg
        try:

            def progress(stage: str, fraction: float | None) -> None:
                with self.lock:  # (the lock the supersede takes: no word of progress follows a `superseded`)
                    if not run.superseded:
                        self._progress(page, msg, stage, fraction)

            try:
                b = self.build(msg["gen"], msg["params"], progress)
            except Interrupted as e:
                return "interrupted", False, {"error": str(e)}
            except ValueError as e:
                return "compiled", False, {"error": str(e)}
            rid = compiled.id_of(b.routine.id, b.stamp)
            with self.lock:
                self.cache[rid] = b
                self.cache.move_to_end(rid)
                while len(self.cache) > CACHE:
                    self.cache.popitem(last=False)
            return "compiled", True, {"data": _data(b, rid)}
        except Exception as e:  # noqa: BLE001 the page is told what happened; the compile thread goes on
            return "compiled", False, {"error": f"not compiled ({type(e).__name__}: {e})"}

    def save(self, page, msg: dict) -> None:
        name, rid = store.check_name(msg.get("name")), msg.get("compiled")
        with self.lock:
            hit = self.cache.get(rid) if isinstance(rid, str) else None
        if hit is None:
            raise ValueError(
                f"routines save: no routine compiled as {rid!r} on this hub (compile it again; this hub keeps the last {CACHE})"
            )
        doc = store.save(
            paths.routines_dir(), name, hit.routine, hit.recipe, hit.stamp
        )  # RoutineError (NameTaken too): a refusal with its words
        self.say(
            page,
            msg,
            "saved",
            True,
            data={"name": doc["name"], "id": doc["id"], "routine": {**doc, **routinebook.described(doc)}},
        )
        self.live._out(routinebook.message())  # (every page's catalogue: the Recorder lists the routine as unrun)

    def get(self, page, msg: dict) -> None:
        try:
            doc = store.meta(paths.routines_dir(), store.check_name(msg.get("name")))
        except FileNotFoundError as e:
            raise ValueError(f"routines get: {e}") from e
        self.say(page, msg, "got", True, data={"routine": {**doc, **routinebook.described(doc)}})

    def list(self, page, msg: dict) -> None:
        """The catalogue (every saved routine's document, with what the runs folder says of it: routinebook.catalogue) answered to this page."""
        self.say(page, msg, "listed", True, data={"routines": routinebook.catalogue()})

    def delete(self, page, msg: dict) -> None:
        try:
            store.delete(paths.routines_dir(), store.check_name(msg.get("name")))
        except (FileNotFoundError, OSError) as e:
            raise ValueError(f"routines delete: {e}") from e
        self.say(page, msg, "deleted", True, data={"name": msg.get("name")})
        self.live._out(routinebook.message())


def _data(b: Built, rid: str) -> dict:
    """A compile's answer: the routine's own facts (never its table), its id (the compiled routine's: table and stamp), the stamp's conditions in a line and
    its check: the verdict a Run is held to (it is run as it is, and for this machine only)."""
    r, check = b.routine, b.stamp["check"]
    peak, accel, cap = check["peak"], check["accel"], check["cap"]
    amp_max = None
    if (
        check["bad"] is None and peak > 0
    ):  # (the crank's peak and acceleration scale with the amplitudes, the first about linearly: an estimate for the next compile, which settles it)
        floor = (
            math.floor(1000 * min(1.0, cap / peak, A_PLAN / accel if accel > 0 else 1.0)) / 1000
        )  # (rounded down: the scale shown is one a compile is not refused at)
        amp_max = floor if floor > 0 else None  # (none: not even 0.001 is within the crank's limits)
    return {
        "id": rid,
        "table": r.id,
        "n": r.n,
        "dt_us": r.dt_us,
        "duration": r.duration,
        "peak": [round(x, 4) for x in r.peak()],
        "preview": model.preview(r),
        "plot": model.plot(r),
        "recipe": b.recipe,
        "roundtrip": b.roundtrip,
        "compiled": b.stamp,
        "conditions": compiled.brief(b.stamp),
        "check": {**check, "ampMax": amp_max, "accelCap": A_PLAN},
    }


def verb(live, page, msg: dict) -> None:
    """The handler of the `routines` rows (host/served/realcmd.py REAL_HANDLERS): the hub's registry runs the action."""
    action = msg.get("action")
    if action not in ("compile", "get", "save", "delete", "list"):  # (the verb table has these five)
        raise ValueError(f"routines: action {action!r}")
    getattr(live.routines, action)(page, msg)


def hello(live) -> dict:
    """hello.generators (every generator's parameters, for the page's form) and hello.routinesDir (where routines are kept)."""
    return {"generators": generators.catalogue(), "routinesDir": str(paths.routines_dir())}
