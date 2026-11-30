"""The landing band of a scenario's drop: how far the platform may sit from settled before the run counts as landed, mm (the one definition:
evals/scenarios.py re-exports it, host/served/realframe.py reads it on the real path, which must not load the scenarios' camera and simulator)."""

SETTLE_MM = 5.0
