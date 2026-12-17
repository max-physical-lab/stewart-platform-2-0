"""docs/parity/rtcore.json (schema parity/1): the old Python runner's log kinds are all listed, the keys are unique, and every item with an
rtcore side names a test function that exists. A kind added to host/served/realrun.py without a parity item fails here. #1272."""

from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PARITY = ROOT / "docs" / "parity" / "rtcore.json"
OLD_RUNNER = ROOT / "host" / "served" / "realrun.py"
ADD_KIND = re.compile(r'\.add\(\s*"([a-z_]+)"')  # self.log.add("kind", ...), also when the kind starts its own line
SILENCE_KIND = re.compile(
    r'"(thread_stall|process_stall|stall_context)"'
)  # _stalled picks one of these by the fields it is given


def _doc() -> dict:
    return json.loads(PARITY.read_text())


def _old_log_kinds() -> set[str]:
    text = OLD_RUNNER.read_text()
    return set(ADD_KIND.findall(text)) | set(SILENCE_KIND.findall(text))


def test_every_log_kind_the_old_runner_writes_has_a_parity_item():
    keys = {item["key"] for item in _doc()["items"] if item["kind"] == "log"}
    missing = {f"log:{kind}" for kind in _old_log_kinds()} - keys
    assert not missing, f"old runner log kinds with no parity item: {sorted(missing)}"


def test_the_schema_is_parity_1_and_the_keys_are_unique():
    doc = _doc()
    assert doc["schema"] == "parity/1"
    keys = [item["key"] for item in doc["items"]]
    assert len(keys) == len(set(keys)), "duplicate parity keys"


def test_an_item_with_an_rtcore_side_names_an_existing_test_function():
    for item in _doc()["items"]:
        if item.get("status") == "open":
            assert item["new"] is None and item["test"] is None, f"{item['key']}: an open item has no new side or test"
            continue
        path, _, name = item["test"].partition("::")
        source = (ROOT / path).read_text()
        pattern = rf"^\s*fn {re.escape(name)}\(" if path.endswith(".rs") else rf"^def {re.escape(name)}\("
        assert re.search(pattern, source, re.M), f"{item['key']}: no test {name} in {path}"
