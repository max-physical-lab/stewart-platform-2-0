"""Process groups for the job runners (tools/stages.py, host/calrun/caljobs.py): hw-console's `hwc.ops.proc` (group_alive, leader_start,
kill_group), imported here so `from core.proc import …` keeps working. A job starts in its own session, so its group id is its leader's
pid and one killpg reaches the whole job, its children included."""

from hwc.ops.proc import group_alive, kill_group, leader_start

__all__ = ["group_alive", "kill_group", "leader_start"]
