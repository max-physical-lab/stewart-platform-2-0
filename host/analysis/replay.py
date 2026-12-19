"""Convert an archived crank recording to its trajectory and provenance fields."""

from __future__ import annotations

from host.tapes import tape, tapestat


def request(rec: tape.TapeFile, peak: float = 600.0, gate: float | None = None) -> dict:
    """The archived replay payload: the recorded command as a traj at DT, labelled with the hash of the bytes sent and the original's
    root (its own `cmd_root`, so a replay of a replay keeps the root: host/analysis/gap.py groups by it)."""
    traj = tapestat.command(rec).tolist()
    body = {
        "traj": traj,
        "dt": tape.REPLAY_DT,
        "peak": peak,
        "cmd_sha1": tape.command_hash(traj),
        "replay_of": tapestat.identity(rec)["cmd_root"],
    }
    if gate is not None:
        body["gate"] = gate
    return body
