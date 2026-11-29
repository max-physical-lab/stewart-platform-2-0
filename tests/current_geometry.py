"""The platform model the tests run on: the CURRENT geometry (felix's main, 108.6 mm crank: the built hardware), never the local web/assets
(a stale checkout's rig and stewart.xml, 68.8 mm: a self-consistent pair of an older build, which closes its loops and passes tests the real
machine would not). The directory is named by SP2_CURRENT_ASSETS (rig.json and stewart.xml, with meshes/); its two files are checked by md5
against the current build. Without it, the platform tests are skipped, not run on the stale pair.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

import pytest

RIG_MD5 = "169b346b8f62fa8e1dc38ee913111d15"  # felix main's web/assets/rig.json (108.6 mm crank)
XML_MD5 = "5d2d690c032e37652afde3af06104d3b"  # felix main's web/assets/stewart.xml (the same build)


def _md5(path: Path) -> str:
    return hashlib.md5(path.read_bytes()).hexdigest()


def current_platform():
    """(rig dict, xml path) of the current geometry, or skip the test with the reason."""
    root = os.environ.get("SP2_CURRENT_ASSETS")
    if not root:
        pytest.skip("needs the current geometry: set SP2_CURRENT_ASSETS to felix's web/assets (rig.json, stewart.xml, meshes/)")
    rig_p, xml_p = Path(root) / "rig.json", Path(root) / "stewart.xml"
    if not (rig_p.exists() and xml_p.exists()):
        pytest.skip(f"SP2_CURRENT_ASSETS={root}: rig.json and stewart.xml are not both there")
    if _md5(rig_p) != RIG_MD5 or _md5(xml_p) != XML_MD5:
        pytest.skip(f"SP2_CURRENT_ASSETS={root}: not the current build (rig.json and stewart.xml md5 differ from the pinned pair)")
    return json.loads(rig_p.read_text()), xml_p
