"""The core with something taken out, as a shared library: a copy of firmware/g474's sources with text patches applied, built on its own, for the
tests that show a fix is what stops a failure (the emulated machine with the fix removed must fail the way the board did)."""

from __future__ import annotations

import ctypes as C
import hashlib
import shutil
import subprocess

from host.emu import applib as A
from host.emu.lib import EXT, FW

# core/fw_slots.c, 2026-11-26 (the stall of the third drives, docs/hardware/controller-g474.md §6): a read the port's full FIFO refused is asked again on the
# next timer tick (`leg.retry`), and a position older than FW_READ_MAX is asked on the timer's slot whoever else carries it
NO_READ_RETRY = {"core/fw_slots.c": [("(f->cfg.hardened && f->leg[i].retry)", "0"), ("bool starved = f->cfg.hardened && ", "bool starved = false && ")]}


def build(patches: dict[str, list[tuple[str, str]]]) -> C.CDLL:
    """The core library built from the sources with `patches` ({file: [(text, replacement)]}; a text that is not there is an error), bound for AppC(lib=)."""
    h = hashlib.md5(repr(sorted(patches.items())).encode())
    for f in sorted([*(FW / "core").glob("*"), *(FW / "test").glob("*.[ch]"), FW / "Makefile"]):  # the sources too: a cached build of older ones is another core
        h.update(f.read_bytes())
    key = h.hexdigest()[:8]
    work = FW / "build" / f"mutant-{key}"
    if not (work / "build" / f"libg474sim.{EXT}").exists():
        shutil.rmtree(work, ignore_errors=True)
        work.mkdir(parents=True)
        for part in ("core", "test"):
            shutil.copytree(FW / part, work / part)
        shutil.copy(FW / "Makefile", work / "Makefile")
        for name, edits in patches.items():
            text = (work / name).read_text()
            for old, new in edits:
                assert old in text, f"{name}: {old!r} is not there"
                text = text.replace(old, new)
            (work / name).write_text(text)
        done = subprocess.run(["make", "-C", str(work), "-s", f"build/libg474sim.{EXT}"], capture_output=True, text=True)
        if done.returncode:
            raise RuntimeError(done.stderr[-1500:])
    return A.bind(C.CDLL(str(work / "build" / f"libg474sim.{EXT}")))
