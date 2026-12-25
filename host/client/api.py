"""A script's or an agent's end of the hub: a /ws client of `host.server` (sim, emu or real) with a plain synchronous API (the CLI
over it: host/client/cli.py).

The server's one process owns the machine; this is one more page of it: everyone watches, and the hub's lease (host/session/leasing.py)
says who commands. `claim()` takes the lease and renews it every hello.leaseRenewS (it lapses after 5 s of silence); a command is
refused with `Refused` (its words are the server's) unless this client leads or nobody does. Stop and a script's Stop never claim
(every page's). A success has no reply on the wire, so a command waits for what it is for (`power` its state, `move` its plan; the
others a short settle for a refusal) and raises `Refused` when one comes. This client connects as `role=agent` (host/session/leasing.py).

The socket is read by a thread of its own (an asyncio loop): `frame()` is the latest one, `wait()` and `wait_for()` look at the frames
as they come, and a fatal error from the server (its host died) raises in whatever is waiting."""

from __future__ import annotations

import logging
import asyncio
import json
import threading
import time
from collections import deque
from collections.abc import Callable
from typing import Any, cast

import numpy as np

from host import jsonlog
import aiohttp

from core import paths
from host.session import holding, policy
from host.base.fwcfg import const
from host.base import tracking  # the one score of a motion (host/base/tracking.py)
from host.base.rigdata import PARK_POSE  # (a park's target)
from host.link import reads  # the firmware's age past which a read is not where the leg is
from host.base.refused import Refused  # the one refusal (host/base/refused.py)
from .powerwait import answered, left_of, stop_answered
from .digest import RestHold, busy
from .reasons import move_why, saved_as, short_why, stale_reads, written

RENEW = 1.0  # s between claims that keep the lease, when the hello does not say (hello.leaseRenewS)
TRACE = 4000  # frames kept for scoring (~2 min at the hub's ~30 a second: a motion is certified to take less)
KEEPALIVE = 1.0  # s between this client's unsolicited pongs: the hub counts any received frame as a sign of life (aiohttp: a received
# chunk resets its ping timer and cancels the pending pong deadline), and ignores a pong (no reply). The hub pings after 10 s of silence
# (hwc.serve.app.HEARTBEAT), so 1 s is a tenth of that: a live client is never pinged, and a relayed link's late pong never closes it
START = (
    2 * policy.CERTIFY_S + 15.0
)  # s a script's start may go without a word from the server (its certifications' progress stirs the wait: the server refuses a start whose worker is silent CERTIFY_S)
SETTLE = 0.7  # s a command waits for a refusal when nothing else says it went (a power action's REPLY_TIMEOUT is 0.5)
PARK_OFF_S = 10.0  # s for the board to say `off` after a park's release was sent
JOB_POLL_S = 0.1  # s between asks of a running job's record (the watchdog writes its end within one 50 ms pass)
POWER_S = 5.0  # s: how long a power action may take to show; an Enable has besides
# the check stroke of the board (firmware/g474/core/fw_prove.c), made again for each leg it enables again, about 0.2 s of F3 0, F3 1 and zero with each
POWER_WAIT = {"enable": (1 + const("PROVE_TRIES")) * (const("PROVE_T") + 0.2) + POWER_S}
EXPECT = {"enable": "on", "stop": "stopped"}  # the machine state a power action ends in (host/link/wire.py STATES)


def scored(rows: list, target, t_cmd: float, planned_s: float | None) -> dict:
    """The score (host/base/tracking.py) of the trace's `rows` (t, pose, setpoint, readAge ms) from `t_cmd`, with the reads' age when the frames said it."""
    ages = np.array([np.nan if r[3] is None else r[3] / 1000 for r in rows], float)  # (s; NaN: no frame said)
    return tracking.score(
        [r[0] for r in rows],
        [r[1] for r in rows],
        [r[2] for r in rows],
        target,
        t_cmd,
        planned_s,
        age=ages if np.isfinite(ages).any() else None,
        fresh_s=reads.READ_FRESH,
    )


class Client:
    def __init__(self, url: str | None = None, timeout: float = 30.0, who: str | None = None):
        url = url or paths.url(
            "dev"
        )  # (None: the dev hub, deploy/ops.json; a default here would read the table at import)
        self.url = url  # (the hub's address as asked: its HTTP routes are beside the socket)
        self._state(who)
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._loop.run_forever, name="hwc-client", daemon=True)
        self._thread.start()
        try:
            self._call(self._connect(holding.ws_url(url)), timeout)
            if not self.wait_until(lambda: self.hello_msg is not None, timeout, "the server's hello"):
                raise TimeoutError(f"no hello from {url} within {timeout:g} s")
        except BaseException:
            self.close()
            raise

    def _state(self, who: str | None) -> None:
        """What a message and a wait read, before any socket."""
        self._cv = threading.Condition()
        self.hello_msg: dict | None = None
        self.you: int | None = None
        self.fatal: str | None = None
        self.lost: str | None = None  # why the lease is gone (renewal refused), once it is
        self._frame: dict | None = None
        self.trace: deque = deque(
            maxlen=TRACE
        )  # (t, pose, setpoint, readAge ms) of the frames that came: what a motion is scored on
        self.ticks: deque = deque(
            maxlen=TRACE
        )  # (t, overruns, skipped) of the host's tick as each frame said (what a short move's `why` differences)
        self._session: Any = None  # the aiohttp session, opened by connect
        self._ws: Any = None  # the websocket, opened by connect
        self._seq = 0
        self._refused: list[dict] = []
        self.recorded: list[dict] = []  # the server's `recorded` messages: a recording written
        self.previews: list[
            dict
        ] = []  # the server's `preview` messages: a throw's or drop's predicted flight (`sim preview`'s answer)
        self.planned: list[dict] = []  # the server's `planned` messages: a move's plan (move's answer)
        self.rest_moving = (
            False  # a frame of the last `wait ball_at_rest` saw the ball moving (False: it was at rest already)
        )
        self.rest_since: float | None = (
            None  # the frame time the ball at rest was first seen at rest (the last `wait ball_at_rest`)
        )
        self.trials: list[dict] = []  # the server's `trial` messages: a timed trial's end and its evidence
        self.ready_doc: dict | None = None  # the latest `readiness` message (host/session/modegate.py)
        self.answers: dict[
            str, dict
        ] = {}  # a verb's own reply by the id it was sent with (cal.*, calrun.*: host/calrun/calreads.py answer)
        self.stirred = 0.0  # monotonic s of the server's last word of work under way (a progress message, a frame's certifying that changed): `wait_until(stir=True)`
        self._certifying: object = None
        self._ids = 0
        self.who = who  # what a claim calls this client (shown to the pages, never trusted)
        self.doing = ""  # what it is claiming for, its name when `who` is not given (host/client/trials.py claim_for)
        self._closed = False
        self._renewing = None
        self._reader = None  # the read task (_read), once connected
        self._keeper = None  # the keepalive task (_keep), once connected

    @classmethod
    def offline(cls) -> Client:
        """A client with no socket and no thread: it takes the server's words (`hear`) and waits on them (`wait_until`), for a test of that."""
        c = cls.__new__(cls)
        c._state(None)
        return c

    # ---- the socket ----
    def _call(self, coro, timeout: float = 5.0):
        return asyncio.run_coroutine_threadsafe(coro, self._loop).result(timeout)

    async def _connect(self, url: str) -> None:
        self._session = aiohttp.ClientSession()
        self._ws = await self._session.ws_connect(url, max_msg_size=0)
        self._reader = asyncio.ensure_future(self._read())
        self._keeper = asyncio.ensure_future(self._keep())

    async def _keep(self) -> None:
        """An unsolicited pong every KEEPALIVE s, while the socket is open (see KEEPALIVE): the hub's silence timer restarts on each."""
        while not self._ws.closed:
            await asyncio.sleep(KEEPALIVE)
            try:
                await self._ws.pong()
            except ConnectionError:  # the socket went: the reader says so
                return

    async def _read(self) -> None:
        try:
            async for m in self._ws:
                if m.type == aiohttp.WSMsgType.TEXT:
                    self.hear(json.loads(m.data))
        finally:
            with self._cv:
                self._closed = True
                self._cv.notify_all()

    def _kept(self, m: dict) -> None:
        """A frame of the platform's pose and setpoint joins the trace a motion is scored on (host/base/tracking.py)."""
        if (h := m.get("host")) and h.get("pose") is not None and h.get("setpoint") is not None:
            self.trace.append((m["t"], h["pose"], h["setpoint"], h.get("readAge")))
        if (tick := (m.get("host") or {}).get("tick")) and "overruns" in tick:
            self.ticks.append(
                (m["t"], tick["overruns"], tick.get("skipped"))
            )  # (skipped None where the hub's tick block carries none: not measured, never a default 0)

    def hear(self, m: dict) -> None:
        with self._cv:
            kind = m.get("type")
            self._stir(kind, m)
            if kind == "hello":
                self.hello_msg, self.you = m, m.get("you")
            elif kind == "frame":
                self._frame, self._seq = m, self._seq + 1
                self._kept(m)
            elif kind in (
                "refused",
                "trial",
                "planned",
                "preview",
            ):  # (kept in order: a refusal, a timed trial's verdict, a plan)
                {"refused": self._refused, "trial": self.trials, "planned": self.planned, "preview": self.previews}[
                    kind
                ].append(m)
            elif kind == "recorded" or (kind == "error" and "record" in m):  # (a recording written, or why one was not)
                self.recorded.append({"name": m.get("record"), **m})
            elif kind == "readiness":
                self.ready_doc = m
            elif "ok" in m and isinstance(m.get("id"), str) and m["id"].startswith("cli-"):
                self.answers[m["id"]] = m
            elif kind == "error" and m.get("fatal"):
                self.fatal = m.get("message", "fatal")
            self._cv.notify_all()

    def _stir(self, kind: str | None, m: dict) -> None:
        """`stirred` by a word of work under way: a verb's progress (routines compile's), a frame's `certifying` that changed. Under the lock."""
        if kind == "frame":
            if (c := (m.get("host") or {}).get("certifying")) is not None and c != self._certifying:
                self.stirred = time.monotonic()
            self._certifying = c
        elif m.get("action") == "progress":
            self.stirred = time.monotonic()

    def wait_until(self, pred: Callable[[], bool], timeout: float, what: str = "", stir: bool = False) -> bool:
        """Until `pred()` (under the lock), True; False after `timeout` s (`stir`: `timeout` s with no word of work under way, `stirred`:
        a long certification or compile that tells its progress is waited for, #416). A fatal server error or a closed socket raises."""
        t0 = time.monotonic()
        with self._cv:
            while not pred():
                if self.fatal is not None:
                    raise RuntimeError(f"the server's host is gone: {self.fatal}")
                if self._closed:
                    raise ConnectionError(f"the connection closed{f' while waiting for {what}' if what else ''}")
                if (left := (max(t0, self.stirred) if stir else t0) + timeout - time.monotonic()) <= 0:
                    return False
                self._cv.wait(left)
        return True

    # ---- what the machine says ----
    @property
    def job(self) -> str | None:
        """The id of the Move the hub planned last for this client (`job <id>` looks it up, after a restart of the hub too); None: none planned,
        or a dry one."""
        return self.planned[-1].get("job") if self.planned else None

    def hello(self) -> dict:
        if self.hello_msg is None:
            raise ConnectionError("the hub sent no hello")
        return self.hello_msg

    def frame(self, fresh: bool = False, timeout: float = 5.0) -> dict:
        """The latest frame; `fresh`: the next one to come."""
        with self._cv:
            seq = self._seq
        if not self.wait_until(lambda: self._frame is not None and (not fresh or self._seq > seq), timeout, "a frame"):
            raise TimeoutError(f"no frame within {timeout:g} s")
        assert self._frame is not None
        return self._frame

    def wait_for(self, pred: Callable[[dict], bool], timeout: float = 20.0) -> bool:
        """Until `pred(frame)` holds on a frame (the latest one counts); False after `timeout` s."""
        return self.wait_until(lambda: self._frame is not None and pred(self._frame), timeout, "a frame")

    def wait(self, state: str | tuple, timeout: float = 20.0) -> bool:
        """Until the machine's power state is `state` (a name or a tuple of them; `ball_at_rest`: until the ball is; `idle`: until nothing
        moves, digest.busy); False after `timeout` s."""
        if state == "idle":
            return self.wait_for(lambda f: not busy(f["host"]), timeout)
        if state == "ball_at_rest":
            hold = RestHold()
            ok = self.wait_for(hold, timeout)
            self.rest_since, self.rest_moving = hold.since, hold.moving
            if ok and hold.blocker:
                raise Refused(hold.blocker[1], code=hold.blocker[0])
            return ok
        want = (state,) if isinstance(state, str) else state
        return self.wait_for(lambda f: f["host"]["power"]["state"] in want, timeout)

    # ---- what it is told ----
    @property
    def renew(self) -> float:
        """s between the claims that keep the lease (the server's hello.leaseRenewS)."""
        return float((self.hello_msg or {}).get("leaseRenewS", RENEW))

    def _claim_msg(self) -> dict:
        return {"type": "claim", **({"who": who} if (who := self.who or self.doing) else {})}

    def claim(self, timeout: float = 5.0) -> None:
        """Take the lease and keep it (renewed every `renew` s) until `close()`. Refused: another page holds it."""
        self.command(
            self._claim_msg(),
            until=lambda: self._frame is not None and self._frame.get("driver") == self.you,
            timeout=timeout,
        )
        if self._renewing is None:
            self._renewing = asyncio.run_coroutine_threadsafe(self._renew(), self._loop)

    def let_go(self) -> None:
        """Stop renewing the lease: it lapses, and another may claim."""
        if self._renewing is not None:
            self._renewing.cancel()
            self._renewing = None

    def take(self, timeout: float = 5.0) -> None:
        """`claim.take`: a person's takeover: refused to this client (`take_gui_only`); here for the tests and the record."""
        self.command(
            {"type": "claim", "action": "take"},
            until=lambda: self._frame is not None and self._frame.get("driver") == self.you,
            timeout=timeout,
        )

    async def _renew(self) -> None:
        while True:
            await asyncio.sleep(self.renew)
            with self._cv:
                mark = len(self._refused)
            await self._ws.send_str(json.dumps(self._claim_msg()))
            await asyncio.sleep(0.3)
            with self._cv:
                if (r := next((m for m in self._refused[mark:] if m.get("re") == "claim"), None)) is not None:
                    self.lost = r.get("message", "the lease is gone")
                    self._cv.notify_all()
                    return

    def command(
        self, msg: dict, until: Callable[[], bool] | None = None, timeout: float = 5.0, stir: bool = False
    ) -> None:
        """Send `msg`; `Refused` if the server says no. With `until`: return once it holds (TimeoutError after `timeout` s; `stir`: s with no
        word of work under way, `wait_until`); without, after SETTLE s with no refusal."""
        # (`job` is a read of the journal: it takes no lease and moves nothing)
        if self.lost is not None and msg.get("type") != "job":
            raise Refused(f"the lease was lost: {self.lost}", re=msg.get("type"))
        with self._cv:
            mark = len(self._refused)

        def refusal() -> dict | None:
            own_stop = msg.get("type") == "power" and msg.get("action") == "stop" and isinstance(msg.get("ask"), int)
            return next(
                (
                    m
                    for m in self._refused[mark:]
                    if m.get("re") == msg.get("type") and (not own_stop or m.get("ask") == msg["ask"])
                ),
                None,
            )

        self._call(self._ws.send_str(json.dumps(msg)))
        done = self.wait_until(
            lambda: refusal() is not None or (until is not None and until()),
            timeout if until else SETTLE,
            "an answer",
            stir and until is not None,
        )
        with self._cv:
            if (r := refusal()) is not None:
                raise Refused(r.get("message", "refused"), re=r.get("re"), code=r.get("code"), job=r.get("job"))
        if until is not None and not done:
            raise TimeoutError(f"{msg} did not take effect within {timeout:g} s")

    def ask(self, msg: dict, timeout: float = 10.0, *, stir: bool = True) -> object:
        """Send `msg` with an id of its own and wait for its reply (a verb that answers its page: cal.*, calrun.*) -> the reply's data."""
        with self._cv:
            self._ids += 1
            mid = f"cli-{self._ids}"
            ask = self._ids
        if msg.get("type") == "power" and msg.get("action") == "stop":
            msg = {**msg, "ask": ask}
        self.command({**msg, "id": mid}, until=lambda: mid in self.answers, timeout=timeout, stir=stir)
        with self._cv:
            answer = self.answers.pop(mid)
        if (
            answer.get("type") == "routines" and answer.get("ok") is False
        ):  # (a verb that fails as an answer, not a refusal: routines compile)
            raise Refused(str(answer.get("error") or answer.get("action")))
        return (
            answer["data"] if "data" in answer else {k: answer[k] for k in ("runs", "routines") if k in answer}
        )  # (`runs list` answers its two lists as they are told to a page)

    def power(self, action: str, timeout: float | None = None, **fields) -> None:
        timeout = POWER_WAIT.get(action, POWER_S) if timeout is None else timeout
        if action in (
            "enable",
            "release",
        ):  # (a platform still settling refuses both, and `next` says so: "once at rest". The command waits, #714)
            self.wait_for(lambda f: f.get("power_can", {}).get(action) != "moving", timeout)
        if action == "stop" and self.who:  # (a Stop claims nothing: it says who presses it itself, #777)
            fields = {**fields, "who": self.who}
        if action == "stop":
            start = time.monotonic()
            self.ask({"type": "power", "action": "stop", **fields}, timeout=timeout, stir=False)
            if not self.wait_until(
                lambda: self._frame is not None and stop_answered(self._frame),
                max(0.0, timeout - (time.monotonic() - start)),
                "stopped after the board accepted Stop",
            ):
                raise TimeoutError(
                    f"power stop: board accepted it but state did not become stopped within {timeout:g} s"
                )
            return
        state = EXPECT.get(action)
        want = (
            (state, "fault") if action == "enable" else (state,)
        )  # (an Enable that ends in a fault is over: said at once, #873)
        left = left_of(self._frame) if action == "enable" else None  # (an Enable sent from a fault: #984)
        until = None if state is None else (lambda: self._frame is not None and answered(self._frame, want, left))
        self.command({"type": "power", "action": action, **fields}, until, timeout)
        if action == "enable" and self._frame is not None and (now := self._frame["host"]["power"])["state"] == "fault":
            raise Refused(f"enable: the machine faulted: {now['fault']}", re="power")

    def mode(self, name: str) -> None:
        self.command({"type": "mode", "mode": name})

    def move(self, target, speed: float | None = None, dry: bool = False, timeout: float = START) -> dict:
        """Go: a certified move to `target` (6 numbers, mm and deg from pose 0) at `speed` (None: the server's own default); `dry`: planned and told only. The plan
        ({T, Tmin, binding, dry})."""
        with self._cv:
            mark = len(self.planned)
        self.command(
            {
                "type": "move",
                "target": [float(x) for x in target],
                **({} if speed is None else {"speed": speed}),
                **({"dry": True} if dry else {}),
            },
            lambda: len(self.planned) > mark,
            timeout,
        )
        return self.planned[mark]

    def preview(self, msg: dict, timeout: float = START) -> dict:
        """`sim preview`: the predicted flight the emulated world answers with (a throw's keys, or a drop's), as the server describes it."""
        with self._cv:
            mark = len(self.previews)
        self.command(msg, lambda: len(self.previews) > mark, timeout)
        return self.previews[mark].get("throw") or {}

    def finish_move(self, plan: dict, target, timeout: float = START, t_cmd: float | None = None) -> dict:
        """What a move did, after `move` returned its plan: {outcome, pose, score, why?, warning?}. `outcome` is the hub's job record's (`job <id>`:
        done, short, stale, dropped; not_sent; unknown), asked until it is not `running`, for `plan.T` s plus `timeout` (TimeoutError after
        that); a hub whose plan names no job cannot say: `unknown`. `score` is host/base/tracking.py's against `target`, over the frames from
        `t_cmd` (the host time the command went out: `self.frame()["t"]` before it was sent)."""
        t_cmd = self.frame()["t"] if t_cmd is None else t_cmd
        limit = float(plan["T"]) + timeout
        if (job := plan.get("job")) is None:
            self.frame(fresh=True)
            # (returning while it moves would let the lease go, and the hub then holds the machine part way)
            if not self.wait_for(lambda f: f["host"]["move"] is None or f["host"]["power"]["state"] != "on", limit):
                raise TimeoutError(
                    f"the move did not end within {limit:g} s (the frames' host block says how far it got)"
                )
            why = "this hub gives no job id, so it cannot say how the move ended"
            record = {"status": "unknown", "reason": why, "evidence": [{}]}
        else:
            record = self._job_end(job, limit)
        pose = record["evidence"][-1].get("pose")
        f = self.frame(fresh=True)
        out, mm, deg, _ticks = self._measured(
            f["host"]["pose"] if pose is None else pose, target, t_cmd, float(plan["T"])
        )
        outcome = record["outcome"] if record["status"] == "ended" else record["status"]
        out = {"outcome": outcome, **out}
        if why := move_why(record, mm, deg):
            out["why"] = why
        return out

    def _job_end(self, job: str, limit: float) -> dict:
        """The job's record once it is not `running`; TimeoutError after `limit` s."""
        end = time.monotonic() + limit
        while True:
            record = cast("dict", self.ask({"type": "job", "job": job}))
            if record["status"] != "running":
                return record
            if time.monotonic() >= end:
                raise TimeoutError(f"the move did not end within {limit:g} s: job {job}'s record still says running")
            time.sleep(JOB_POLL_S)

    def _measured(self, pose, target, t_cmd: float, planned_s: float | None) -> tuple[dict, float, float, list]:
        """({pose, score, warning?} of a motion that stands at `pose`, its distance from `target` (mm, deg), the frames' ticks)."""
        pose = np.asarray(pose, float)
        mm, deg = tracking.residual(pose, target)
        with self._cv:
            rows, ticks = list(self.trace), list(self.ticks)
        out: dict = {"pose": [round(float(x), 3) for x in pose], "score": scored(rows, target, t_cmd, planned_s)}
        if mark := stale_reads(
            out["score"]
        ):  # (the numbers rest on the encoders' word, which was late: said beside `done` and `short` alike)
            out["warning"] = mark
        return out, mm, deg, ticks

    def follow_stream(self, target, timeout: float = START, t_cmd: float | None = None) -> dict:
        """What a stream target did, after `stream` was sent: {outcome: done | short, pose, score, why?, warning?}. A stream has no job, so it is
        judged here from the frames: the filter is on its way (host.stream.moving) until the plate has arrived at what the walk certified, or the
        machine leaves `on` (a target shorter than a frame never shows as moving); `short` is farther than the tolerance from `target`, and `why`
        the fault, loss, cancel or limit the frames say (a target past the stream's budget is stopped short: `limit`)."""
        t_cmd = self.frame()["t"] if t_cmd is None else t_cmd
        self.wait_for(lambda f: bool((f["host"]["stream"] or {}).get("moving")), 1.5)
        if not self.wait_for(
            lambda f: (
                (f["host"]["stream"] is not None and not f["host"]["stream"]["moving"])
                or f["host"]["power"]["state"] != "on"
            ),
            timeout,
        ):
            raise TimeoutError(
                f"the stream did not end within {timeout:g} s (the frames' host block says how far it got)"
            )
        f = self.frame(fresh=True)
        out, mm, deg, ticks = self._measured(f["host"]["pose"], target, t_cmd, None)
        out = {"outcome": "done" if tracking.arrived(mm, deg) else "short", **out}
        if out["outcome"] != "done":
            out["why"] = short_why(f["host"], out["score"], ticks, t_cmd, mm, deg)
        return out

    def park(self, speed: float | None = None, dry: bool = False, timeout: float = START) -> dict:
        """A certified move to the park pose (host/base/rigdata.py PARK_POSE), then the drives released; returns the plan
        ({T, Tmin, binding, dry}) once they are off. The wait is a move's (`finish_move`): a fault mid-park ends the job, so it is
        answered at once: `Refused` saying why the record does not say `done` and the pose it stopped at. `dry`: planned only."""
        with self._cv:
            mark = len(self.planned)
        t_cmd = self.frame()["t"]  # (host time of the command: the score's start, as `move`'s)
        msg = {"type": "park", **({} if speed is None else {"speed": speed}), **({"dry": True} if dry else {})}
        self.command(msg, lambda: len(self.planned) > mark, timeout)
        plan = self.planned[mark]
        if dry:
            return plan
        out = self.finish_move(plan, PARK_POSE, START, t_cmd)
        if out["outcome"] != "done":
            raise Refused(f"park: {out['why']} (stopped at {out['pose']})", re="park")
        # (the record says the release was sent: the board's word lags it)
        if not self.wait_for(lambda f: f["host"]["power"]["state"] == "off", PARK_OFF_S):
            raise TimeoutError(f"park: released, but the board did not say off within {PARK_OFF_S:g} s")
        return plan

    def readiness(self, timeout: float = 5.0) -> dict:
        """Which modes may run now, and why not (readiness.get: the server's document)."""
        self.ready_doc = None
        self.command({"type": "readiness", "action": "get"}, lambda: self.ready_doc is not None, timeout)
        assert self.ready_doc is not None
        return self.ready_doc

    def calrun(self, action: str, **kw) -> None:
        """A calibration run's command (`calrun.<action>`)."""
        self.command({"type": "calrun", "action": action, **kw})

    def send(self, msg: dict) -> None:
        """Send `msg` as it is and wait for nothing (the tests' raw end; not a CLI command)."""
        self._call(self._ws.send_str(json.dumps(msg)))

    def _script_up(self) -> bool:
        return self._frame is not None and self._frame["host"]["script"] is not None

    def script(self, name: str, timeout: float = START, **params) -> None:
        """Start a saved routine, recorded under a stamped name."""
        self.command({"type": "script", "name": name, **params}, self._script_up, timeout, stir=True)

    def save_routine(self, prefix: str, gen: str, params: dict, timeout: float = 130.0) -> str:
        """Compile generator `gen` with `params` on the hub (the routines verb) and save it as `<prefix>-<its id's first 10>` (a routine is its id: the same
        one already saved, under this name or another, is that name). -> the saved routine's name, for `script("routine", routine=…)` and `record`."""
        got = self.ask({"type": "routines", "action": "compile", "gen": gen, "params": params}, timeout)
        assert isinstance(got, dict)
        name = f"{prefix}-{got['id'][:10]}"
        try:
            self.ask({"type": "routines", "action": "save", "name": name, "compiled": got["id"]}, timeout)
        except Refused as e:
            if (twin := saved_as(str(e))) is not None:
                return twin
            if "is taken" not in str(e):  # (a name that carries the id: taken is this routine)
                raise
        return name

    def stop_script(self) -> None:
        self.command({"type": "stopScript"})

    def record(self, name: str, script: str, timeout: float = START, **params) -> None:
        """Run `script` (a routine: `record(name, "routine", routine=NAME)`) and record it (host/served/realrecord.py) as <runs_dir>/<name>.json (core.paths)."""
        self.command({"type": "script", "name": script, "record": name, **params}, self._script_up, timeout, stir=True)

    def wait_recorded(self, name: str, timeout: float = 60.0) -> dict:
        """The server's word that recording `name` is written ({name, path, samples, ended}); Refused with its words if not, TimeoutError after `timeout` s."""
        if not self.wait_until(lambda: any(m["name"] == name for m in self.recorded), timeout, "the recording"):
            raise TimeoutError(f"recording {name} not written within {timeout:g} s")
        return written(next(m for m in self.recorded if m["name"] == name))

    def close(self) -> None:
        if self._loop.is_closed():  # closed already
            return
        if self._renewing is not None:
            self._renewing.cancel()
        if self._reader is not None:
            self._reader.cancel()
        if self._keeper is not None:
            self._keeper.cancel()
        ws = self._ws
        try:
            if ws is not None and not ws.closed:
                self._call(ws.close())
            if self._session is not None:
                self._call(self._session.close())
        except Exception as e:  # noqa: BLE001 closing a socket that is already gone
            jsonlog.event(
                logging.getLogger(__name__),
                logging.WARNING,
                "close_failed",
                f"client: close failed: {type(e).__name__}: {e}",
            )
        self._loop.call_soon_threadsafe(self._loop.stop)
        self._thread.join(3.0)
        if (
            not self._thread.is_alive() and not self._loop.is_closed()
        ):  # its kqueue and self-pipe: 3 fds held until GC otherwise
            self._loop.close()

    def __enter__(self) -> Client:
        return self

    def __exit__(self, *exc) -> None:
        self.close()
