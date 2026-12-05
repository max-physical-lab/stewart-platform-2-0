"""host/served/realrun.py RealRunner.start freezes the start-up heap (#344): a full collection over the hub's ~166 k long-lived objects took
30–42 ms on oscar and 190 ms on a loaded felix (#362: it killed a chirp); frozen, 0.01–0.28 ms. The broken variant (no freeze) leaves the
freeze count at 0 and a full collection walking the whole heap."""

from __future__ import annotations

import gc
from typing import Any, cast

from tests.test_real_jump_guard import Machine, runner


def test_start_moves_the_long_lived_heap_out_of_the_collector():
    gc.unfreeze()
    keep = [[i] for i in range(50_000)]  # a long-lived heap the session would hold (lists: tracked by the collector)
    r = runner(cast(Any, Machine()))
    try:
        r.start()
        assert gc.get_freeze_count() >= len(keep)
        assert len(gc.get_objects()) < len(keep)  # what is still tracked is what came after the start, not the heap
    finally:
        r.stop()
        gc.unfreeze()
