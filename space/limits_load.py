"""The checked readers of the built joint-limits table: a file swept under other terms (source/provenance.py) is refused here.

The check lives outside space/limits.py on purpose: the clearance tables (space/cleartables.py) import limits for fnv, and their
version (space/clearstamp.py) is pinned to that whole import closure (tests/test_clearstamp.py), so a provenance edit there would
fail the pin though the tables' content cannot change. Every production reader of the limits takes them through this module: `checked` on a
JSON already read, `from_assets` for the built file. Limits itself checks only the geometry (its signatures).
"""

from __future__ import annotations

import json

from source import provenance
from core import paths

from .limits import Limits
from .terms import limits_terms


def checked(data: dict) -> dict:
    """`data` (joint_limits JSON as read) once its record says it was swept under the current terms; RuntimeError otherwise."""
    provenance.check("joint_limits.json", terms=limits_terms())
    return data


def from_assets(rig: dict, catalog: dict | None = None) -> Limits:
    """The Limits of the built assets (core.paths.joint_limits_json), refused when stale: every production reader takes its ranges here."""
    return Limits(checked(json.loads(paths.joint_limits_json().read_text())), rig, catalog)
