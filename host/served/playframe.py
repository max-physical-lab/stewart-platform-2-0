"""A recorded run as the frames the control page's pipeline takes: GET /api/runs/{name}/frames (sp2.playframes/1), the one source of a playback.

The page's Recorder plays a run ("4D video") by feeding these frames through the same bus a live frame goes through (web/control/playback/), and
`host.client runs frames NAME [--t T | --t0 A --t1 B]` reads the same frames (`--full` for the whole of each, else its time and poses). The frames are built
here, from the run's replay document (host/served/runbundle.py: t, q, base.pose, extra.setpoint, setpoint_joints, sent, read; meta.script_t/script_T), with
the envelope of a live frame (host/session/hostframe.py `envelope`, its host block's keys): `t` is the run's own time (s from its first tick), `q` the
joints at the pose the encoders read (the document's, drawn without IK), `host.setpoint`/`target`/`targetJoints` what the host commanded, `host.q` the crank
reads (a run exported before `extra.read` has none: null, as a machine not read yet), `host.script` {name, elapsed, T} through a routine's recording (elapsed 0 on the way home).
What the document does not hold is not made up: no `sim`, no ball, no estimate; `power` says `on` (a script runs only with the machine on; a session's
power history is in its events), `driver` and `lease` nobody's. `host.playback` {name, kind, T, hz} marks the frame as a recording's.

A run is played only by the hub of its own kind: a SIM hub's runs are the emulated machine's, a REAL hub's the real machine's (the manifest's `machine`):
another's is refused (`wrong_kind`), here and not in the page."""

from __future__ import annotations

import asyncio
import json
import math
from collections.abc import Awaitable, Callable

import numpy as np
from aiohttp import web

from core import paths
from host.safety import boardstate
from host.session import hostframe
from . import runbundle

SCHEMA = "sp2.playframes/1"
HZ = 30  # frames a second: a live frame's rate (host/served/realframe.py FRAME_HZ)
MAX_FRAMES = (
    20_000  # frames one answer holds (a 10 min run at HZ is 18 000): a longer window is read in parts, --t0/--t1
)


class PlayError(ValueError):
    """A request the run or the hub cannot serve; `status` the HTTP code, `code` a word for the client."""

    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status, self.code = status, code


def kind_of(machine: str | None) -> str | None:
    """`emu` or `real` of a manifest's machine ("real:/dev/…" and the like); None: the run does not say."""
    return None if not isinstance(machine, str) else machine.partition(":")[0] or None


def load(name: str, hub_kind: str) -> dict:
    """The run's replay document, if the run is this hub's kind (PlayError otherwise: 404 no such run, 409 another machine's, 422 unreadable)."""
    if not paths.RECORD_NAME.fullmatch(name):
        raise PlayError(400, "bad_name", f"run {name!r}: a recording's name (letters, digits, '_', '.', '-')")
    try:
        doc = json.loads(runbundle.doc_file(name).read_text())
    except FileNotFoundError as e:
        raise PlayError(404, "no_run", f"run {name!r}: there is no such recording on this hub") from e
    except (OSError, ValueError) as e:
        raise PlayError(
            422, "unreadable", f"run {name!r}: its document cannot be read ({type(e).__name__}: {e})"
        ) from e
    got = kind_of((doc.get("meta") or {}).get("machine"))  # (the manifest's `machine` is this one)
    if got is not None and got != hub_kind:
        raise PlayError(
            409,
            "wrong_kind",
            f"run {name!r} was recorded on the {got} machine: this hub is {hub_kind} and plays only its own kind's runs",
        )
    return doc


def _script_window(meta: dict) -> tuple[float, float, str] | None:
    at, span = meta.get("script_t"), meta.get("script_T")
    if not isinstance(at, (int, float)) or not isinstance(span, (int, float)):
        return None
    return float(at), float(span), str((meta.get("routine") or {}).get("name") or meta.get("script") or "routine")


def _rows(a, i: int):
    return None if a is None else a[i]


def one(doc: dict, i: int, window, kind: str, hz: int) -> dict:
    """The frame of the document's sample `i`."""
    t = float(doc["t"][i])
    ex = doc.get("extra") or {}
    pose = list(doc["base"][i]["pose"])
    sp = _rows(ex.get("setpoint"), i)
    sj = _rows(ex.get("setpoint_joints"), i)
    read = _rows(ex.get("read"), i)
    # a routine run's script is on the frames through the whole recording: the way home (elapsed 0), the routine, then its end (elapsed T), as the host's was
    script = (
        None
        if window is None
        else {"name": window[2], "elapsed": round(min(max(t - window[0], 0.0), window[1]), 3), "T": window[1]}
    )
    mode = "script" if script is not None else "idle"
    host = {
        "t": t,
        "mode": mode,
        "power": {
            "state": "on",
            "drives": [],
            "fault": None,
            "clearable": False,
            "held": None,
            "doubted": [],
            "motor": None,
            "next": [],
            "waiting": None,
        },
        "pose": pose,
        "setpoint": sp,
        "qTarget": None,
        "q": read,
        "qd": None,
        "unreachable": False,
        "lost": None,
        "lostCamera": None,
        "folded": False,
        "cancelled": False,
        "trim": None,
        "trimDropped": 0,
        "resynced": 0,
        "unposed": 0,
        "target": sp,
        "targetJoints": sj,
        **hostframe.no_mode(script=script),
        "link": None,
        "tick": None,
        "failed": None,
        "late_frames": 0,
        "recording": None,
        "zeros": None,
        "playback": {"name": doc["name"], "kind": kind, "T": float(doc["t"][-1]), "hz": hz},
    }
    return hostframe.envelope(
        t=round(t, 4),
        w=0.0,
        q=list(doc["q"][i]),
        pose=pose,
        mode=mode,
        paused=False,
        k=1.0,
        rt=1.0,
        driver=None,
        lease={"holder": None, "who": None, "ttl": None, "held": False},
        power_can={},
        machine={"kind": kind, "link": "connected", "why": None, "device": None, "sn": None},
        board=boardstate.classify(boardstate.Facts(state="on", mode=mode)),
        shadow=None,
        host=host,
    )


def indices(t: list[float], t0: float, t1: float, hz: int) -> list[int]:
    """The samples nearest each 1/hz s of [t0, t1] (a sample once: the document is sampled at about FPS, the frames at hz)."""
    a = np.asarray(t, float)
    steps = np.arange(t0, min(t1, a[-1]) + 1e-9, 1 / hz)
    idx = np.searchsorted(a, steps)
    idx = np.clip(idx, 0, len(a) - 1)
    left = np.clip(idx - 1, 0, len(a) - 1)
    pick = np.where(np.abs(a[left] - steps) <= np.abs(a[idx] - steps), left, idx)
    return sorted({int(i) for i in pick})


def frames(
    doc: dict, kind: str, *, t0: float | None = None, t1: float | None = None, t: float | None = None, hz: int = HZ
) -> dict:
    """{schema, name, title, kind, T, hz, script, frames}: the run's frames in [t0, t1] s (default: the whole run), or the one at `t`."""
    times = doc["t"]
    if not times:
        raise PlayError(422, "empty", f"run {doc.get('name')!r}: no samples")
    T = float(times[-1])
    if t is not None:
        if not math.isfinite(t) or not 0 <= t <= T:
            raise PlayError(400, "bad_time", f"t={t}: the run lasts 0 to {T:g} s")
        lo = hi = t
    else:
        lo, hi = 0.0 if t0 is None else t0, T if t1 is None else t1
        if not (math.isfinite(lo) and math.isfinite(hi)) or lo > hi:
            raise PlayError(400, "bad_time", f"t0={t0} t1={t1}: an interval inside 0 to {T:g} s")
    window = _script_window(doc.get("meta") or {})
    idx = [int(np.abs(np.asarray(times, float) - lo).argmin())] if t is not None else indices(times, lo, hi, hz)
    if len(idx) > MAX_FRAMES:
        raise PlayError(413, "too_long", f"{len(idx)} frames asked, at most {MAX_FRAMES}: ask in parts (t0, t1)")
    return {
        "schema": SCHEMA,
        "name": doc["name"],
        "title": runbundle.doc_title(doc),
        "kind": kind,
        "T": T,
        "hz": hz,
        "script": None if window is None else {"name": window[2], "at": window[0], "T": window[1]},
        "frames": [one(doc, i, window, kind, hz) for i in idx],
    }


def _number(request: web.Request, key: str) -> float | None:
    raw = request.query.get(key)
    if raw is None:
        return None
    try:
        return float(raw)
    except ValueError as e:
        raise PlayError(400, "bad_time", f"{key}={raw!r}: a number of seconds") from e


def answer(name: str, hub_kind: str, request: web.Request) -> dict:
    return frames(
        load(name, hub_kind), hub_kind, t=_number(request, "t"), t0=_number(request, "t0"), t1=_number(request, "t1")
    )


def handler(kind: str) -> Callable[[web.Request], Awaitable[web.Response]]:
    async def serve(request: web.Request) -> web.Response:
        try:
            body = await asyncio.to_thread(answer, request.match_info["name"], kind, request)
        except PlayError as e:
            return web.json_response({"error": e.code, "message": str(e)}, status=e.status)
        return web.json_response(body)

    return serve
