"""What a Plant refuses beyond a model that is not constrained for its motion_space.json
(source/assetsfresh.py `constrained`): both files agree with each other but not with the assets.

- the motion space is older than the rig, catalog and joint tables beside it (source/assetsfresh.py `signature_check`,
  which compares space/signature.py's signature): SEARCH, CLEAR or ERR moved on and `npm run space` was not rerun.

The judgement is the one the push gate and the deploy make (source/assetsfresh.py); this module only orders it for a Plant."""

from __future__ import annotations

from pathlib import Path

from source import assetsfresh


def admit(xml: Path) -> tuple:
    """What a Plant on `xml` checks before it runs on the assets, in its order (plant/plant.py __init__): the motion space
    (assetsfresh.constrained), the build (assetsfresh.build_check), and the motion space's signature (assetsfresh.signature_check).
    Returns constrained's (signature, home, envelope); RuntimeError on a refusal."""
    signature, home, envelope = assetsfresh.constrained(xml)
    assetsfresh.build_check(xml)
    assetsfresh.signature_check(xml, signature)
    return signature, home, envelope
