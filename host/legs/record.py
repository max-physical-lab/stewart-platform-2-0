"""Shim (P4.5 deletes it): the run tape is host/tape.py (P4.3b); the run statistics and the command identity are host/tapestat.py (P4.3c)."""

from host.tape import REPLAY_DT, QUEUE, Recording, RunWriter, append_stat, command_hash, read  # noqa: F401
from host.tapestat import command, recording_hash, stat_of  # noqa: F401
