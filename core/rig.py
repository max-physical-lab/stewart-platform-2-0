"""The served rig (web/assets/rig.json): the one reader of the geometry every real-machine owner uses. The hub's gate stamps and checks
calibration against it (host/cal/calgeom.py), the plans run on it (host/served/realtwin.py) and the deploy check gates with it
(host/preflight.py). It lives below host and host/served so that the check and the hub read the same file the same way.

stdlib only, the file read at each call (a rebuilt rig.json is what the next caller sees)."""

import json

from core import paths


def rig_of() -> dict:
    return json.loads(paths.rig_json().read_text())
