"""The served rig (rig.json (generated in web/assets/)): the one reader of the geometry every real-machine owner uses. The hub's gate stamps and checks
calibration against it (host/link/calgeom.py), the plans run on it (host/served/realtwin.py) and the deploy check gates with it
(host/tools/preflight.py). It lives below host and host/served so that the check and the hub read the same file the same way.

stdlib only, the file read at each call (a rebuilt rig.json is what the next caller sees)."""

import json
from pathlib import Path
from typing import Any

from core import paths


def rig_bytes(path: Path | None = None) -> bytes:
    """The raw bytes of the served rig, or of the rig.json at `path`: the one read; a caller that also needs the file's sha
    takes both the document and the hash from these bytes (json.loads of the same read)."""
    return (paths.rig_json() if path is None else path).read_bytes()


def rig_of(assets: Path | None = None) -> dict[str, Any]:
    """The served rig, or the rig.json of the assets directory `assets` (a build being checked)."""
    return json.loads(rig_bytes(None if assets is None else assets / "rig.json"))
