"""What a Plant refuses beyond a model that is not constrained for its motion_space.json
(balance/plant.py `_constrained`): both files agree with each other but not with the assets.

- the motion space is older than the rig, catalog and joint tables beside it (space/signature.py: their JSON
  alone, ~10 ms): SEARCH, CLEAR or ERR moved on and `npm run space` was not rerun;
- (`surveyed`) the model's contacts were checked for another motion space, or never: balance/contacts.py
  checks that released and dragged the platform passes no part through another and writes
  `<text name="contacts">` last in `npm run space`. The check and the certifier before it
  (balance/collapse.py, balance/envelope.py) run unchecked."""

from __future__ import annotations

import json
import xml.etree.ElementTree as ET
from pathlib import Path

from space.signature import assets_signature


def built_on(assets: Path) -> str:
    """Where the assets beside `assets` were built (provenance.json's build platform and commit), for the refusal."""
    try:
        build = json.loads((assets / "provenance.json").read_text())["build"]
        return f"built on {build['platform']} at {build['commit']}"
    except (OSError, ValueError, KeyError):
        return "built on an unknown platform (no provenance.json)"


def check_fresh(xml: Path, signature: str, surveyed: bool = True) -> None:
    """RuntimeError unless motion_space.json (its `signature`) is the space the assets beside `xml` define now
    and, if `surveyed`, `xml`'s contacts were checked for it."""
    where = f"{xml.parent.name}/motion_space.json"
    if (now := assets_signature(xml.parent)) != signature:
        raise RuntimeError(f"{where} is not the motion space the assets beside it define now "
                           f"({signature} vs {now}; assets {built_on(xml.parent)}): harvest them, don't rebuild here; "
                           "run `npm run space` only on the machine that builds the record")
    if surveyed:
        texts = {t.get("name"): t.get("data") for t in ET.parse(xml).iter("text")}
        if texts.get("contacts") != signature:
            raise RuntimeError(f"the contacts of {xml.name} were not checked for {where} "
                               f"({texts.get('contacts')} vs {signature}): run `npm run space`")
