"""What a Plant refuses beyond a model that is not constrained for its motion_space.json
(balance/plant.py `_constrained`): both files agree with each other but not with the assets.

- the motion space is older than the rig, catalog and joint tables beside it (space/signature.py: their JSON
  alone, ~10 ms): SEARCH, CLEAR or ERR moved on and `npm run space` was not rerun;
- (`surveyed`) the model's contact pairs were surveyed for another motion space, or none: balance/contacts.py
  writes them (and `<text name="contacts">`) last in `npm run space`, and without them a released platform
  falls through itself. The survey and the certifier before it (balance/collapse.py, balance/envelope.py) run
  unsurveyed."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path

from space.signature import assets_signature


def check_fresh(xml: Path, signature: str, surveyed: bool = True) -> None:
    """RuntimeError unless motion_space.json (its `signature`) is the space the assets beside `xml` define now
    and, if `surveyed`, `xml` carries the contact pairs surveyed for it."""
    where = f"{xml.parent.name}/motion_space.json"
    if (now := assets_signature(xml.parent)) != signature:
        raise RuntimeError(f"{where} is not the motion space the assets beside it define now "
                           f"({signature} vs {now}): run `npm run space`")
    if surveyed:
        texts = {t.get("name"): t.get("data") for t in ET.parse(xml).iter("text")}
        if texts.get("contacts") != signature:
            raise RuntimeError(f"the contact pairs of {xml.name} were not surveyed for {where} "
                               f"({texts.get('contacts')} vs {signature}): run `npm run space`")
