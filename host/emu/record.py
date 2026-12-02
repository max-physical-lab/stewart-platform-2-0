"""A simulated machine's records: the drive commands (DriveLink's log), the frames on the buses (World.wlog) and the frames the firmware
sent (World.sent). A test or a bounded run reads them whole (a list, every entry); a service that runs for days (the emulator, the SIM
hub's in-process machine, the REAL hub's shadow) keeps only the newest KEEP of each, or they grow by every frame for as long as it runs
(measured on felix 2026-12-02: the emulator and the shadow at 11 GB each after 14 h, the machine in swap)."""

from __future__ import annotations

from collections import deque

type Record = list | deque

# The newest entries a long-running machine keeps of each record: about 6 s of plant time at the 2.7 k entries per s a machine streaming
# at 800 Hz writes. What reads one at run time reads the last few ms (CMachine's boot waits for each leg's first F5 after the enable).
KEEP = 1 << 14


def record(keep: int | None) -> Record:
    """A new record: every entry (keep None) or only the newest `keep`."""
    return [] if keep is None else deque(maxlen=keep)
