"""What a Plant refuses beyond a model that is not constrained for its motion_space.json
(source/assetsfresh.py `constrained`): both files agree with each other but not with the assets.

- the motion space is older than the rig, catalog and joint tables beside it (space/signature.py: their JSON
  alone, ~10 ms): SEARCH, CLEAR or ERR moved on and `npm run space` was not rerun."""

from __future__ import annotations

import json
from pathlib import Path

from source import assetsfresh
from space.signature import assets_signature


def admit(xml: Path) -> tuple:
    """What a Plant on `xml` checks before it runs on the assets, in its order (plant/plant.py __init__): the motion space
    (assetsfresh.constrained), the build (assetsfresh.build_check), and this check. Returns constrained's (signature, home, envelope);
    RuntimeError on a refusal."""
    signature, home, envelope = assetsfresh.constrained(xml)
    assetsfresh.build_check(xml)
    check_fresh(xml, signature)
    return signature, home, envelope


def built_on(assets: Path) -> str:
    """Where the assets beside `assets` were built (provenance.json's build platform and commit), for the refusal."""
    try:
        build = json.loads((assets / "provenance.json").read_text())["build"]
        return f"built on {build['platform']} at {build['commit']}"
    except (OSError, ValueError, KeyError):
        return "built on an unknown platform (no provenance.json)"


def check_fresh(xml: Path, signature: str) -> None:
    """RuntimeError unless motion_space.json (its `signature`) is the space the assets beside `xml` define now."""
    where = f"{xml.parent.name}/motion_space.json"
    if (now := assets_signature(xml.parent)) != signature:
        raise RuntimeError(f"{where} is not the motion space the assets beside it define now "
                           f"({signature} vs {now}; assets {built_on(xml.parent)}): harvest them, don't rebuild here; "
                           "run `npm run space` only on the machine that builds the record")
