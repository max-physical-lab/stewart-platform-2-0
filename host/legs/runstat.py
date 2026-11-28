"""Moved to host/tapestat.py, the one home of run statistics (docs/unify-plan/05 P2.4a); this name stays until P4.5."""

from host.tapestat import MAX_DELAY, MIN_PEAK, stat  # noqa: F401 — re-exported: host.legs.runstat.stat is host.tapestat.stat
