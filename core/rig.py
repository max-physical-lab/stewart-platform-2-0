"""The served rig (rig JSON (generated in web/assets/)): the one reader of the geometry every real-machine owner uses. The hub's gate stamps and checks
calibration against it (host/link/calgeom.py), the plans run on it (host/served/realtwin.py) and the deploy check gates with it
(host/tools/preflight.py). It lives below host and host/served so that the check and the hub read the same file the same way.

stdlib only, the file read at each call (a rebuilt rig JSON is what the next caller sees)."""

import json
from pathlib import Path
from typing import Any

from core import paths


def rig_bytes(path: Path | None = None) -> bytes:
    """The raw bytes of the served rig, or of the rig JSON at `path`: the one read; a caller that also needs the file's sha
    takes both the document and the hash from these bytes (json.loads of the same read)."""
    return (paths.rig_json() if path is None else path).read_bytes()


def rig_of(assets: Path | None = None) -> dict[str, Any]:
    """The served rig, or the rig JSON of the assets directory `assets` (a build being checked)."""
    return json.loads(rig_bytes(None if assets is None else assets / "rig.json"))


def physics(rig: dict[str, Any]) -> dict[str, Any]:
    """The rig as the physics reads it, which is what a computed product is keyed on (#948): without its prose (`note`) and its
    wiring (legs[i].motor_id, the drive's CAN address). Everything else stays, a field added later included: a product may then be
    made again needlessly, never kept wrongly."""
    out = {k: v for k, v in rig.items() if k != "note"}
    if "legs" in out:
        out["legs"] = [{k: v for k, v in leg.items() if k != "motor_id"} for leg in out["legs"]]
    return out


def zero_placement_of(rig: dict[str, Any]) -> dict[str, Any]:
    """The platform's zero placement (pose 0: the CAD export's placement of the platform, lifted), every reader's one way in (#696).

    The key is `platform.zero_placement`, alone: a rig JSON built before the rename (#795, `platform.home`) is refused with the
    rebuild command. The build's version term (twin/buildterms.py VERSION) makes such assets stale for the judge, so a deploy refuses them too."""
    platform: dict[str, Any] = rig.get("platform") or {}
    if "zero_placement" not in platform:
        raise RuntimeError(
            "rig JSON has no platform.zero_placement (built before #795, with the old `home` key): run `npm run assets` to rebuild web/assets/rig.json"
        )
    place: dict[str, Any] = platform["zero_placement"]
    return place
