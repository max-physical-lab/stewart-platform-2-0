"""The motion space from Python: design/space_server.mjs over JSON lines.

The same web/motion code the pages run, not a port: one node process per
Python process (started on first use, stopped at exit; its stderr is this
process's), plus any a caller starts and closes itself (own_server: parallel
walks, one per thread); each Space is a platform of its own on it, starting at zero (pose 0) and
carrying its IK branch, so every query walks on from where the last one
left it. A Space's session closes with it (close(), or when collected).
A server that dies or answers out of turn is killed: the Spaces on it lost
their platforms and raise SpaceError from then on; a new Space starts a new
server.

    s = Space()
    w = s.segment([0, -60, 0, 0, 0, 0])   # Walk(pose≈[0, -43.0, …], u≈0.72, stop={…, 'text': …})

Poses are [x, y, z mm, roll, pitch, yaw deg] relative to zero (pose 0, web/kin; home, the rest pose, is motion_space.json's).
A stop is the violation that ends a walk (web/motion/kinematic.js), with
'text', a one-line description; None means the target was reached.
"""

from __future__ import annotations

import atexit
import json
import subprocess
import threading
import weakref
from dataclasses import dataclass
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent


class SpaceError(RuntimeError):
    pass


class _Server:
    def __init__(self):
        self.proc = subprocess.Popen(["node", str(ROOT / "design" / "space_server.mjs")], cwd=ROOT,
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, bufsize=1)
        self.lock, self.next = threading.Lock(), 0
        self.closing: list[int] = []  # sessions to close, queued by finalizers (which must not take the lock)
        ready = self._read()
        self.signature, self.margin = ready["signature"], ready["margin"]  # spaceSignature of the assets
        self.err = ready["err"]  # {'e', 'rho'}: the operational error (web/motion/error.js ERR)

    def _fail(self, why: str) -> SpaceError:
        """Gone or out of step: stopped for good (server() starts another)."""
        if self.alive():
            self.proc.kill()
        return SpaceError(f"design/space_server.mjs {why} (exit {self.proc.wait()}; its stderr is above)")

    def _read(self) -> dict:
        line = self.proc.stdout.readline()
        if not line:
            raise self._fail("stopped")
        try:
            return json.loads(line)
        except json.JSONDecodeError:
            raise self._fail(f"wrote a line that is not JSON: {line!r}") from None

    def _send(self, op: str, **kw) -> dict:  # the lock held
        self.next += 1
        rid = self.next
        try:
            self.proc.stdin.write(json.dumps({"id": rid, "op": op, **kw}) + "\n")
            self.proc.stdin.flush()
        except (BrokenPipeError, ValueError):
            raise self._fail("is gone") from None
        out = self._read()
        if out.get("id") != rid:
            raise self._fail(f"answered {out.get('id')} to request {rid}")
        return out

    def request(self, op: str, **kw) -> dict:
        with self.lock:
            while self.closing:
                self._send("close", session=self.closing.pop())  # an error: already closed
            out = self._send(op, **kw)
        if "error" in out:
            raise SpaceError(f"{op}: {out['error']}")
        return out

    def alive(self) -> bool:
        return self.proc.poll() is None

    def close(self) -> None:
        if self.alive():
            self.proc.stdin.close()
            try:
                self.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()
        for f in (self.proc.stdin, self.proc.stdout):
            if not f.closed:
                f.close()


_server: _Server | None = None
_server_lock = threading.Lock()


def server() -> _Server:
    """The process-wide server (started on first use, again if it died)."""
    global _server
    with _server_lock:
        if _server is None or not _server.alive():
            _server = _Server()
            atexit.register(_server.close)
        return _server


def own_server() -> _Server:
    """A server of the caller's own, not the process-wide one: parallel walks
    (one per thread). The caller closes it."""
    return _Server()


@dataclass
class Walk:
    pose: np.ndarray  # the last feasible pose on the line
    u: float  # how far along it, 0..1
    stop: dict | None  # what ended it there (None: reached)


@dataclass
class PathWalk:
    pose: np.ndarray  # the last feasible pose on the polyline
    index: int  # on the segment to poses[index]
    u: float  # how far along that segment, 0..1
    stop: dict | None  # what ended it there (None: the whole polyline)


def _pose(v) -> list[float]:
    v = [float(x) for x in np.ravel(v)]
    if len(v) != 6 or not all(np.isfinite(v)):
        raise ValueError(f"a pose is 6 finite coordinates, got {v}")
    return v


def _close(srv: _Server, session: int) -> None:
    srv.closing.append(session)  # sent before the next request (a finalizer may run inside one)


class Space:
    """A platform walking the machine's motion space (starts at zero, pose 0): every
    pose of the operational error's ball (`err`) around a pose must be feasible."""

    def __init__(self, srv: _Server | None = None):
        self.srv = srv or server()
        self.session = self.srv.request("open")["session"]
        self._finalize = weakref.finalize(self, _close, self.srv, self.session)
        self.signature, self.margin, self.err = self.srv.signature, self.srv.margin, self.srv.err

    def close(self) -> None:
        """End this platform's session (sent with the next request; idempotent)."""
        self._finalize()

    def _ask(self, op: str, **kw) -> dict:
        return self.srv.request(op, session=self.session, **kw)

    def reset(self) -> None:
        """Back to zero (pose 0)."""
        self._ask("reset")

    def forget(self) -> None:
        """Drop the server's probe memo (every Space on it shares it): near a
        boundary a verdict under the operational error can depend on earlier
        walks (web/collide/probe.js forget). With reset() first (the walk's
        start memo is per platform: web/motion/space.js) the next walk is its
        own, as long as no other Space probes on this server meanwhile; its
        verdicts still depend on its own chords."""
        self._ask("forget")

    def check(self, pose, meshes: bool = True) -> dict | None:
        """The stop at `pose` (None: feasible, and the platform moves there).
        meshes: False = the kinematic constraints only."""
        return self._ask("check", pose=_pose(pose), meshes=meshes)["stop"]

    def report(self, pose) -> dict:
        """The nominal geometry at `pose`, feasible or not (no error ball):
        {'pairs': [{a, b, d mm}] closer than the margin (0: touching), 'joints':
        [{leg, joint, past deg}] past their swept range}; or {'reach': legs}
        when it does not close (the platform stays). The platform moves there."""
        return {k: v for k, v in self._ask("report", pose=_pose(pose)).items() if k != "id"}

    def segment(self, to, meshes: bool = True) -> Walk:
        """Walk the straight line to `to`; the platform ends at the walk's pose.
        meshes: False = the kinematic constraints only (IK, joint tables)."""
        out = self._ask("segment", to=_pose(to), meshes=meshes)
        return Walk(np.array(out["pose"]), out["u"], out["stop"])

    def certify_path(self, poses) -> PathWalk:
        """Walk the polyline through `poses` (n × 6) from the current pose,
        segment by segment, to the first violation; the platform ends at the
        last feasible pose, on its IK branch."""
        rows = np.atleast_2d(np.asarray(poses, float))
        if not len(rows):
            raise ValueError("certify_path: no poses")
        out = self._ask("path", poses=[_pose(p) for p in rows])
        return PathWalk(np.array(out["pose"]), out["index"], out["u"], out["stop"])

    def slice(self, axis: int, sign: int) -> dict:
        """The feasible interval's end along one axis from the current pose:
        {'kinematic', 'scan', 'certify'} -> {'value', 'stop'} (certify: the
        walk's guarantee, to its resolution: web/motion/space.js)."""
        return {k: v for k, v in self._ask("slice", axis=axis, sign=sign).items() if k != "id"}

    def pose(self) -> np.ndarray:
        return np.array(self._ask("state")["pose"])

    def crank_deg(self) -> np.ndarray:
        """Crank angles (web/kin q[0], deg) at the current pose."""
        return np.array(self._ask("state")["crankDeg"])
