"""A script's or an agent's end of the hub (sim, emu or real): hwc.client.api's Client with the platform's commands (the CLI over it:
host/client/cli.py): a certified move and how it ended, a park, a script and its recording, and what a frame of the platform says."""

from __future__ import annotations

import time
from collections import deque
from typing import cast

import numpy as np

from core import paths
from host.base import tracking  # the one score of a motion (host/base/tracking.py)
from host.base.machines import const
from host.base.rigdata import PARK_POSE  # (a park's target)
from hwc.motor import reads  # the firmware's age past which a read is not where the leg is
from host.session import policy
from host.session.holding import HOLDS as holding
from hwc.client.api import EXPECT, POWER_S, SETTLE
from hwc.client.api import Client as HubClient
from hwc.serve.refused import Refused

from .digest import RestHold, busy, way_out
from .reasons import move_why, saved_as, short_why, stale_reads, written

__all__ = ["EXPECT", "SETTLE", "START", "Client", "Refused"]

TRACE = 4000  # frames kept for scoring (~2 min at the hub's ~30 a second: a motion is certified to take less)
START = (
    2 * policy.CERTIFY_S + 15.0
)  # s a script's start may go without a word from the server (its certifications' progress stirs the wait: the server refuses a start whose worker is silent CERTIFY_S)
PARK_OFF_S = 10.0  # s for the board to say `off` after a park's release was sent
JOB_POLL_S = 0.1  # s between asks of a running job's record (the watchdog writes its end within one 50 ms pass)
# the check stroke of the board (firmware/g474/core/fw_prove.c), made again for each leg it enables again, about 0.2 s of F3 0, F3 1 and zero with each
POWER_WAIT = (1 + const("PROVE_TRIES")) * (const("PROVE_T") + 0.2) + POWER_S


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


class Client(HubClient):
    # (an Enable that has boards to prove takes longer than the other power actions)
    power_wait = {"enable": POWER_WAIT}

    def __init__(self, url: str | None = None, timeout: float = 30.0, who: str | None = None):
        # (None: the dev hub, deploy/ops.json; a default here would read the table at import)
        super().__init__(url or paths.url("dev"), timeout, who)

    def ws_url(self, url: str) -> str:
        return holding.ws_url(url)

    def _state(self, who: str | None) -> None:
        super()._state(who)
        self.trace: deque = deque(
            maxlen=TRACE
        )  # (t, pose, setpoint, readAge ms) of the frames that came: what a motion is scored on
        self.ticks: deque = deque(
            maxlen=TRACE
        )  # (t, overruns) of the host's tick as each frame said (what a short move's `why` differences)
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
        self.trials: list[dict] = []  # the server's `trial` messages: a timed trial's end and its verdict
        self.ready_doc: dict | None = None  # the latest `readiness` message (host/session/modegate.py)
        self._certifying: object = None

    def _kept(self, m: dict) -> None:
        """A frame of the platform's pose and setpoint joins the trace a motion is scored on (host/base/tracking.py)."""
        if (h := m.get("host")) and h.get("pose") is not None and h.get("setpoint") is not None:
            self.trace.append((m["t"], h["pose"], h["setpoint"], h.get("readAge")))
        if (tick := (m.get("host") or {}).get("tick")) and "overruns" in tick:
            self.ticks.append((m["t"], tick["overruns"]))

    def _heard(self, kind: str | None, m: dict) -> bool:
        if kind in ("trial", "planned", "preview"):  # (kept in order: a timed trial's verdict, a plan)
            {"trial": self.trials, "planned": self.planned, "preview": self.previews}[kind].append(m)
        elif kind == "recorded" or (kind == "error" and "record" in m):  # (a recording written, or why one was not)
            self.recorded.append({"name": m.get("record"), **m})
        elif kind == "readiness":
            self.ready_doc = m
        else:
            return False
        return True

    def _stir(self, kind: str | None, m: dict) -> None:
        """`stirred` also by a frame's `certifying` that changed. Under the lock."""
        if kind != "frame":
            return super()._stir(kind, m)
        if (c := (m.get("host") or {}).get("certifying")) is not None and c != self._certifying:
            self.stirred = time.monotonic()
        self._certifying = c

    # ---- what the machine says ----
    @property
    def job(self) -> str | None:
        """The id of the Move the hub planned last for this client (`job <id>` looks it up, after a restart of the hub too); None: none planned,
        or a dry one."""
        return self.planned[-1].get("job") if self.planned else None

    def busy(self, frame: dict) -> bool:
        return busy(frame["host"])

    def way_out(self, frame: dict) -> str | None:
        return way_out(frame, self.you, self.who)

    def wait(self, state: str | tuple, timeout: float = 20.0) -> bool:
        """Until the machine's power state is `state` (a name or a tuple of them; `ball_at_rest`: until the ball is; `idle`: until nothing
        moves, digest.busy); False after `timeout` s."""
        if state == "ball_at_rest":
            hold = RestHold()
            ok = self.wait_for(hold, timeout)
            self.rest_since, self.rest_moving = hold.since, hold.moving
            if ok and hold.blocker:
                raise Refused(hold.blocker[1], code=hold.blocker[0])
            return ok
        return super().wait(state, timeout)

    # ---- what it is told ----
    def needs_lease(self, msg: dict) -> bool:
        return msg.get("type") != "job"  # (a read of the journal: it takes no lease and moves nothing)

    def _reply(self, answer: dict) -> object:
        # (a verb that fails as an answer, not a refusal: routines compile)
        if answer.get("type") == "routines" and answer.get("ok") is False:
            raise Refused(str(answer.get("error") or answer.get("action")))
        # (`runs list` answers its two lists as they are told to a page)
        return answer["data"] if "data" in answer else {k: answer[k] for k in ("runs", "routines") if k in answer}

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
