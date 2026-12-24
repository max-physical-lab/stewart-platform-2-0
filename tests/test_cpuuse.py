"""core/cpuuse.py: the kernel's counters for this process, read from its own struct by word offset, so a slip of one word shows as another counter."""

import os
import sys
import time

import pytest

from core import cpuuse
from tests.allowance import allowed

MAC = pytest.mark.skipif(sys.platform != "darwin", reason="the counters are macOS's proc_pid_rusage")


@pytest.mark.timing
@MAC
@allowed(premise="proc_pid_rusage is macOS's: this host is not darwin")
def test_a_spinning_thread_was_on_a_core_for_as_long_as_it_ran_and_did_not_wait():
    """`wait` is not the kernel's runnable time, which includes running: a slip shows as the spin's own time (or as garbage)."""
    read = cpuuse.counters()
    a, c0, end = read(), time.process_time(), time.perf_counter() + 0.2
    while time.perf_counter() < end:
        pass
    b, ran = read(), time.process_time() - c0
    assert a is not None and b is not None
    busy, fast, wait, cycles, fast_cycles, instructions = (y - x for x, y in zip(a, b, strict=True))
    assert abs(busy - ran) < 0.02 and -1e-6 <= fast <= busy + 1e-6 and -0.01 <= wait < 0.15, (busy, ran, fast, wait)
    assert 0.5 * ran < instructions / 1e9 < 30 * ran, (instructions, ran)
    assert 0.4e9 * ran < cycles < 6e9 * ran and 0 <= fast_cycles <= cycles, (cycles, fast_cycles, ran)
    if fast > 0.05:
        assert 0.4e9 * fast < fast_cycles < 6e9 * fast, (fast_cycles, fast)


@MAC
@allowed(premise="the heat level is macOS's: this host is not darwin")
def test_the_heat_level_is_a_small_number():
    assert cpuuse.thermal()() in range(5)


@MAC
@allowed(premise="the mask of the scheduler's cores is macOS's: this host is not darwin")
def test_the_cores_macos_allows_are_counted_from_its_mask():
    got = cpuuse.allowed()()
    assert got is not None and 1 <= got <= (os.cpu_count() or 0)


def test_where_the_kernel_does_not_say_the_answer_is_none(monkeypatch):
    monkeypatch.setattr(cpuuse.sys, "platform", "linux")
    assert cpuuse.counters()() is None and cpuuse.thermal()() is None and cpuuse.allowed()() is None
