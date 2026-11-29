"""The live session across a restart of its server (host/server.py): no cold boot.

What the session is — the plant (MuJoCo's state), the drives' firmware and the
commands in flight on their bus, the host (its mode, motion, filters), the
camera, the random streams, the timescale, the user's Pause — is written to
PATH when the session parks (host/clock.py: no page, or paused) and when the
server stops, and read back when it starts: the restarted session goes on
from that instant, bit for bit (tests/test_host_snapshot.py runs one on from a
snapshot and from where it stood, and compares). Pages do not survive a
restart: whose target it was (`target_by`) and commands waiting for a way out
are dropped, as is a way out being certified (it is asked again).

What is built from the code and the assets rather than lived is not written:
the MuJoCo models (matched by fingerprint to the restarted session's own; the
snapshot is refused if one is missing), the motion space, the certifier's
thread, the pages' channel, the gate. MjData is written as its fixed-size
arrays (its arena — contacts, constraints — is recomputed by the next step
before it is read). Closures in flight (a drive's queued command) are written
by value (cloudpickle). A snapshot is used only by the same code on the same
assets (`signature`: the Python sources the session runs, uv.lock, the plant's
assets): a deploy of another commit, a rebuilt model, boots cold as before.
A session that died (fatal) leaves none (its state may be what killed it), and
one running again after it parked leaves none either (the file is what it was
while parked; a crash must not take it back there): what is on disk is the
session as it stands, parked, or as it was when the server stopped.
The file is unpickled at start, so it is owner-only (0600), and nothing of it is
unpickled before its JSON header is checked: this code's signature, the body's
hash; anything else boots cold and says why.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import pickle
import sys
import time
import weakref
from pathlib import Path

import cloudpickle
import mujoco
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
PATH = ROOT / "design" / "out" / "live" / "snapshot.pkl"
SOURCES = ("host", "balance", "space", "twin", "catching", "returning", "rally", "mech", "source", "ident")  # every package host/server.py imports (ident: realscripts' excite and the crank HOME)
# what the session reads when it is built (host/delivery.py: Motion's chatter budget; twin/materials.json: the drives
# inertia, the masses; the engine: catalog, clearance tables): data files of the code or the plant assets
ASSETS = ("stewart.xml", "rig.json", "servo.json", "motion_space.json", "joint_limits.json", "meshes", "delivery.json",
          "catalog.json", "clearance.npz")
DATA = ("twin/materials.json",)
# Live's own attributes that are not state: the restarted session's
EXTERNAL = ("rig", "_out", "inbox", "safety", "certifier", "later", "_stop", "thread", "gate", "still", "keep", "fatal", "lease")
SMALL = 200_000  # model arrays up to this many elements are fingerprinted by value (meshes: by the assets' hash)
# model arrays the session changes as it runs (balance/ball.py park, unpark: the ball's weight and
# contact; balance/gate.py: the pairs it shuts; balance/external.py: the weight's body and what
# mj_setConst derives from it, the base's acceleration as gravity; balance/hit.py: the ball's contact spring): state,
# written with the model's reference; any other change makes the fingerprint miss (cold)
MUTABLE = ("geom_contype", "geom_conaffinity", "body_contype", "body_conaffinity", "body_gravcomp", "pair_margin",
           "body_mass", "body_ipos", "body_inertia", "body_subtreemass", "geom_pos", "geom_size", "geom_rbound",
           "geom_aabb", "geom_group", "body_sameframe", "geom_sameframe", "body_invweight0", "dof_invweight0", "dof_M0",
           "cam_poscom0", "light_poscom0", "opt.gravity", "stat.meaninertia", "stat.meanmass", "stat.meansize",
           "geom_solref")
_sig: str | None = None


def signature() -> str:
    """The code and assets this process runs (computed once: what it loaded, not what is on disk later)."""
    global _sig
    if _sig is None:
        h = hashlib.blake2b(digest_size=16)
        h.update(sys.version.encode())
        files = [p for d in SOURCES for p in sorted((ROOT / d).rglob("*.py"))] + [ROOT / f for f in DATA] + [ROOT / "uv.lock"]
        for a in ASSETS:
            p = ROOT / "web" / "assets" / a
            files += sorted(q for q in p.rglob("*") if q.is_file()) if p.is_dir() else [p]
        for p in files:
            h.update(str(p.relative_to(ROOT)).encode())
            h.update(p.read_bytes() if p.exists() else b"-")
        _sig = h.hexdigest()
    return _sig


def fingerprint(m: mujoco.MjModel) -> str:
    """A model's identity: every array's shape, the small ones' values (but MUTABLE's), the options."""
    h = hashlib.blake2b(digest_size=16)
    for name in sorted(dir(m)):
        a = getattr(m, name, None) if not name.startswith("_") else None
        if isinstance(a, np.ndarray):
            h.update(f"{name}{a.shape}{a.dtype}".encode())
            if a.size <= SMALL and name not in MUTABLE:
                h.update(np.ascontiguousarray(a).tobytes())
    h.update(repr([(k, getattr(m.opt, k)) for k in dir(m.opt) if not k.startswith("_") and f"opt.{k}" not in MUTABLE]
                  ).encode())
    return h.hexdigest()


def _get(m: mujoco.MjModel, name: str):
    """A MUTABLE field's value (a copy): a model array, an option's, a statistic's."""
    part, _, key = name.rpartition(".")
    return np.array(getattr(getattr(m, part) if part else m, key))


def _put(m: mujoco.MjModel, name: str, v) -> None:
    part, _, key = name.rpartition(".")
    if part == "stat":
        setattr(m.stat, key, float(v))
    else:
        getattr(getattr(m, part) if part else m, key)[...] = v


def _arrays(d: mujoco.MjData) -> dict:
    return {n: a.copy() for n in dir(d) if not n.startswith("_")
            and isinstance(a := getattr(d, n, None), np.ndarray)}


def _data(m: mujoco.MjModel, state: np.ndarray, arrays: dict) -> mujoco.MjData:
    """An MjData as written: its integration state, the derived arrays as they were (a step
    reads some before recomputing them: the plate's xpos for a push), the arena recomputed."""
    d = mujoco.MjData(m)
    mujoco.mj_setState(m, d, state, mujoco.mjtState.mjSTATE_INTEGRATION)
    mujoco.mj_forward(m, d)
    for n, a in arrays.items():
        dst = getattr(d, n)
        if dst.shape == a.shape:  # the fixed-size ones (an arena array of another size is next step's)
            dst[...] = a
    return d


class _Writer(cloudpickle.Pickler):
    def __init__(self, f, external: dict):
        super().__init__(f, protocol=pickle.HIGHEST_PROTOCOL)
        self.external, self.models = external, {}

    def persistent_id(self, obj):
        if (name := self.external.get(id(obj))) is not None:
            return name
        if isinstance(obj, mujoco.MjModel):
            if id(obj) not in self.models:
                self.models[id(obj)] = fingerprint(obj)
            fp = self.models[id(obj)]
            return ("model", fp, {k: _get(obj, k) for k in MUTABLE})
        return None

    def reducer_override(self, obj):
        if isinstance(obj, mujoco.MjData):
            m = obj.model
            state = np.empty(mujoco.mj_stateSize(m, mujoco.mjtState.mjSTATE_INTEGRATION))
            mujoco.mj_getState(m, obj, state, mujoco.mjtState.mjSTATE_INTEGRATION)
            return _data, (m, state, _arrays(obj))
        return super().reducer_override(obj)


class _Reader(pickle.Unpickler):
    def __init__(self, f, external: dict, models: dict):
        super().__init__(f)
        self.external, self.models = external, models

    def persistent_load(self, pid):
        if isinstance(pid, tuple):
            _, fp, mutable = pid
            if fp not in self.models:
                raise ValueError("a model of the snapshot is not this session's (another build?)")
            m = self.models[fp]
            for k, v in mutable.items():
                _put(m, k, v)
            return m
        return self.external[pid]


def _externals(live) -> dict:
    # by identity: a None, a bool (still, keep, fatal) is every None's, every bool's: not an object of its own
    out = {name: v for name in EXTERNAL if not isinstance(v := getattr(live, name), (type(None), bool, Path))}
    out["live"] = live  # closures in flight may hold the session itself
    return out


def _state(live) -> dict:
    """What is written: the session's own attributes, and the stream's certified cursor (Safety is the
    restarted server's, but where its platform stands and why the stream stopped are this session's)."""
    out = {k: v for k, v in vars(live).items() if k not in EXTERNAL}
    out["@safety"] = (live.safety.cursor.copy(), live.safety.limit)
    return out


_kept: weakref.WeakKeyDictionary = weakref.WeakKeyDictionary()  # session -> what it was when last written


def keep(live, path: Path = PATH) -> None:
    """save(), unless the session is as it was when last written (a page coming or going while paused). A real camera
    (`--camera usb|video`: a thread and a device, vision/sensor.py) is no state a file holds: none is kept, an older one goes."""
    if live.camera != "sim":
        return discard(path, live)
    key = (live.plant.t, live.gate.paused, live.taken)  # what a parked session changes: a command it took
    if _kept.get(live) == key and path.exists():
        return
    save(live, path)
    _kept[live] = key


def save(live, path: Path = PATH) -> None:
    """Write the session (its thread parked or stopped: nothing moves meanwhile). Atomic, owner-only:
    a JSON line (what it is, for which code, the body's hash), then the pickled body."""
    ext = _externals(live)
    buf = io.BytesIO()
    _Writer(buf, {id(v): k for k, v in ext.items()}).dump(_state(live))
    body = buf.getvalue()
    head = {"signature": signature(), "body": hashlib.blake2b(body, digest_size=32).hexdigest(), "ball": live.ball,
            "on": live.host.power == "on", "paused": live.gate.paused, "t": live.plant.t, "saved": time.time()}
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.unlink(missing_ok=True)
    with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as f:
        f.write(json.dumps(head).encode() + b"\n")
        f.write(body)
    os.replace(tmp, path)


def _read(path: Path) -> tuple[dict, bytes]:
    """The header and the body, checked before anything is unpickled: this user's own file, no one
    else may write it, the header plain JSON, the body the one the header hashed. Raises if not."""
    st = path.stat()
    if st.st_uid != os.getuid() or st.st_mode & 0o022:
        raise ValueError(f"{path} is not this user's own, owner-only file")
    data = path.read_bytes()
    line, _, body = data.partition(b"\n")
    head = json.loads(line)
    if hashlib.blake2b(body, digest_size=32).hexdigest() != head.get("body"):
        raise ValueError("its body is not the one written (torn or changed)")
    return head, body


def head(path: Path = PATH) -> dict | None:
    """The snapshot's header if this code may restore it, else None (why: printed; the file goes).
    The code's signature is hashed here, at start (~0.5 s), not when the session first parks."""
    try:
        sig = signature()
        if not path.exists():
            return None
        h, _ = _read(path)
        if not isinstance(h, dict) or h.get("signature") != sig:
            raise ValueError("written by other code or for other assets")
        return h
    except Exception as e:  # torn, foreign, not ours, another build's: boot cold
        print(f"live snapshot not used ({type(e).__name__}: {e}): cold boot", flush=True)
        discard(path)
        return None


def restore(live, path: Path = PATH) -> None:
    """Make `live` (built with the snapshot's ball and power, its thread not started) the
    session written there; raises if it cannot (the caller boots cold). Unpickled only once
    the header says it is this code's and the body is the one written (_read)."""
    h, body = _read(path)
    if h.get("signature") != signature():
        raise ValueError("another build's snapshot")
    models = {fingerprint(m): m for m in _models(live)}
    state = _Reader(io.BytesIO(body), _externals(live), models).load()
    cursor, limit = state.pop("@safety")
    live.__dict__.update(state)
    sf = live.safety  # the stream's last certified pose and why it stopped (its platform is the wall's: anew)
    sf.mover.reset()
    if sf.mover.check(cursor, meshes=False) is not None:  # it was certified there: never
        raise ValueError(f"the stream's certified pose {cursor} is not in this motion space")
    sf.cursor, sf.limit = cursor, limit
    # the pages that set these are gone: whose target it was, commands waiting for a way out, a
    # streamed target waiting for the way into the space (the way itself is the machine's: it goes on)
    live.target_by, live.later, live.held = None, type(live.later)(), None
    live.gate.pause(h["paused"])


def _models(live) -> list:
    """The MjModels the session holds (reached as a snapshot would reach them)."""
    seen: dict = {}

    class Find(_Writer):
        def persistent_id(self, obj):
            if isinstance(obj, mujoco.MjModel):
                seen[id(obj)] = obj
                return "m"
            return super().persistent_id(obj)

        def reducer_override(self, obj):
            if isinstance(obj, mujoco.MjData):
                seen[id(obj.model)] = obj.model
                return int, ()
            return super().reducer_override(obj)
    ext = _externals(live)
    Find(io.BytesIO(), {id(v): k for k, v in ext.items()}).dump(_state(live))
    return list(seen.values())


def discard(path: Path = PATH, live=None) -> None:
    """The snapshot gone (it is not what the session is any more), and the session's last write forgotten."""
    path.unlink(missing_ok=True)
    if live is not None:
        _kept.pop(live, None)
