"""A long-running simulated machine keeps bounded records (host/emu/record.py): the emulator, the SIM hub's in-process machine and the
REAL hub's shadow grew by every frame they ever sent (11 GB each after 14 h on felix, 2026-12-02)."""

from collections import deque

import numpy as np

from host.emu import board as B
from host.emu.record import KEEP, record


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
    assert all(isinstance(r, deque) and len(r) == 64 for r in (w.log, w.wlog, w.sent))  # full and no longer: the newest 64 of each
    assert all(isinstance(r, list) and len(r) > 64 for r in (whole.world.log, whole.world.wlog, whole.world.sent))
    assert np.allclose(kept.world.p.cranks(), whole.world.p.cranks())  # the bound changes what is kept, not what the machine does


def test_the_long_running_builders_pass_the_bound():
    """The three services' builders name KEEP (a builder that drops it grows again)."""
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    for f in ("host/emu/emulator.py", "host/session/siminproc.py", "host/shadow/machine.py"):
        assert "KEEP" in (root / f).read_text(), f
    assert KEEP >= 1 << 12  # enough for what reads one at run time (CMachine's boot: each leg's F5 since the enable, a few ms)
