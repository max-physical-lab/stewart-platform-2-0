"""The one atomic writer for a WHOLE document lives in hw-console (`hwc.ops.durable`: AtomicWriter, write_file, replace_file, replace_path,
fsync_dir, free_name, move_all); this module is this repo's import path for it, so `from core import durable` keeps working. Whole-document
evidence and calibration files go through it: the calibration file and its history, the stage ladder, the last-pose reference, board
records, the bench's npz and json, the owner note. Regenerable build products go through it too, with fullsync=False.

STREAMING writers are the deliberate exceptions: they append as they go, so a crash keeps every record written before it (a rename at the
end would lose the whole stream). They are not whole-document writes, and each keeps its own flush discipline:
  - host/tapes/tape.py RunWriter: the run tape (MCAP), created exclusively at start, written a chunk (tape.CHUNK) at a time;
  - host/base/eventlog.py: the raw link log (RawLog), appended by its writer thread (rotated by size);
  - vision/camd.py rows.jsonl: one row per frame, appended;
  - host/cal/calhist.py append_log: an append-only log with a torn-tail repair, an append plus fsync (a rename would rewrite the log per row):
    the calibration history's index, and the Move jobs' journal (host/served/jobs.py, jobs.jsonl).
tests/test_durable.py scans production code for any rename over a file: none, in this repo, may.

stdlib only (plus hwc.ops, which is): the shell tools and the real-machine path both import it."""

from hwc.ops.durable import (
    DEFAULT_MODE,
    AtomicWriter,
    free_name,
    fsync_dir,
    move_all,
    replace_file,
    replace_path,
    write_file,
)

__all__ = [
    "AtomicWriter",
    "DEFAULT_MODE",
    "free_name",
    "fsync_dir",
    "move_all",
    "replace_file",
    "replace_path",
    "write_file",
]
