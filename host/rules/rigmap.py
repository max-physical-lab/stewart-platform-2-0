"""The rig map, re-exported: the one definition lives in host/base/rigdata.py so every host layer below rules can reach
it. host/served/tape_export.py still names this module, so it stays as the shim."""

from host.base.rigdata import to_crank, to_target

__all__ = ["to_crank", "to_target"]
