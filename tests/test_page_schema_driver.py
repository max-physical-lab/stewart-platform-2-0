"""frame.driver is the page id that holds the lease: an integer, or null for nobody. The page reads it as `#id` and compares it with
hello.you. Asset-free (no emulator, no built products): the schema is checked on a frame dict; the emulator run of test_page_contract.py
checks the host's own frame against the whole schema."""

import json
from pathlib import Path

from jsonschema import Draft202012Validator

ROOT = Path(__file__).resolve().parents[1]
SCHEMA = json.loads((ROOT / "host/schema/page.schema.json").read_text())
# the frame_ext properties alone: a frame dict with just `driver` is checked (the other required keys are not in this test's frame)
FRAME = {k: v for k, v in SCHEMA["$defs"]["frame_ext"].items() if k != "required"}
DRIVER = Draft202012Validator(FRAME)


def test_driver_is_a_page_id_or_null_and_never_a_string():
    """A page id (int) and null pass; a string fails. The schema is the one list; #187 was the string type with the int frame."""
    for ok in (1, 7, None):
        assert DRIVER.is_valid({"driver": ok}), ok
    assert not DRIVER.is_valid({"driver": "x"})
    assert not DRIVER.is_valid({"driver": 1.5})
