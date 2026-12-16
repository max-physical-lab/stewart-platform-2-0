"""A long-running simulated machine keeps bounded records (host/emu/record.py): the emulator, the SIM hub's in-process machine and the
REAL hub's shadow grew by every frame they ever sent (11 GB each after 14 h on felix, 2026-12-02)."""

import ast
import inspect
from collections import deque
from pathlib import Path

import numpy as np

from host.emu import board as B
from host.emu.record import KEEP, record
from host.session import siminproc


def test_a_record_keeps_every_entry_or_only_the_newest():
    whole, kept = record(None), record(3)
    for i in range(10):
        whole.append(i)
        kept.append(i)
    assert whole == list(range(10)) and list(kept) == [7, 8, 9]


def test_a_kept_world_stays_bounded_while_a_whole_one_grows():
    kept = B.build(0, "crude", booted=True, keep=64)
    whole = B.build(0, "crude", booted=True)
    for b in (kept, whole):
        B.run_to(b, b.world.p.t + 1.0)
    w = kept.world
    assert all(
        isinstance(r, deque) and len(r) == 64 for r in (w.log, w.wlog, w.sent)
    )  # full and no longer: the newest 64 of each
    assert all(isinstance(r, list) and len(r) > 64 for r in (whole.world.log, whole.world.wlog, whole.world.sent))
    assert np.allclose(
        kept.world.p.cranks(), whole.world.p.cranks()
    )  # the bound changes what is kept, not what the machine does


BUILDERS = {"build", "wired", "machine_around"}  # the calls that make a simulated machine's records (keep: its bound)
SERVICES = ("host/emu/emulator.py", "host/session/siminproc.py", "host/shadow/machine.py")


def _builder_calls(src: str) -> list[ast.Call]:
    """The builder calls in a source (the AST, not a substring: a KEEP in an import or a comment bounds nothing)."""
    names = [c for c in ast.walk(ast.parse(src)) if isinstance(c, ast.Call)]
    return [
        c for c in names if (c.func.id if isinstance(c.func, ast.Name) else getattr(c.func, "attr", None)) in BUILDERS
    ]


def _unbounded(src: str) -> list[int]:
    """Lines of the builder calls whose `keep` is not KEEP (or `keep`, the parameter a builder threads through: assemble's default
    is KEEP, checked by the test)."""
    out = []
    for c in _builder_calls(src):
        keep = next((k.value for k in c.keywords if k.arg == "keep"), None)
        if not (isinstance(keep, ast.Name) and keep.id in ("KEEP", "keep")):
            out.append(c.lineno)
    return out


def test_the_long_running_builders_pass_the_bound():
    """Every builder call in the three services passes its records' bound (a call that drops it grows again). The checker is
    itself shown to flag a call that drops the bound, and each service must make at least one builder call."""
    assert _unbounded("wired(p, tim, rng, keep=KEEP)\nmachine_around(p, tim, 0, b, l)\nB.build(0, keep=2)\n") == [2, 3]
    root = Path(__file__).resolve().parents[1]
    for f in SERVICES:
        src = (root / f).read_text()
        assert _builder_calls(src) and _unbounded(src) == [], f
    sig = inspect.signature(siminproc.assemble).parameters["keep"]
    assert sig.default is KEEP  # what a run without an explicit bound (the services') keeps
    assert (
        KEEP >= 1 << 12
    )  # enough for what reads one at run time (CMachine's boot: each leg's F5 since the enable, a few ms)
