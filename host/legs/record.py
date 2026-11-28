"""Shim (P4.5 deletes it): the run tape moved to host/tape.py (P4.3b). `stat_of` stays here until tapestat takes it (P4.3c)."""

from host.tape import DT, QUEUE, Recording, RunWriter, append_stat, command, command_hash, read, recording_hash  # noqa: F401

from . import runstat


def stat_of(rec: Recording) -> dict:
    """runstat of the ticks that carried a command (what the engine computes at the end of a run)."""
    T = [x for x in rec.ticks if x.get("theta_cmd")]
    return runstat.stat([x["t"] for x in T], [x["theta_cmd"] for x in T], [x["theta_read"] for x in T])
