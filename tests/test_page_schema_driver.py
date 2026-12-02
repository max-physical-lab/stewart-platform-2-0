"""frame.driver is the page id that holds the lease: an integer, or null for nobody. The page reads it as `#id` and compares it with
hello.you. Asset-free (no emulator, no built products): the schema is checked on a frame dict, and every producer is read from its
source: hwc's page ids (hwc/serve/app.py: `ids` counts up from 0, `you` and the page table take them), hwc's Lease.holder (it takes the
page id of the command that holds the lease), and host/session/leasing.py (driver and lease_frame pass the holder through).
The emulator run of test_page_contract.py (the frame against the whole schema) confirms the same in its own time."""

import json
import re
from pathlib import Path

import hwc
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


def test_hwc_page_ids_are_ints_and_the_hello_you_is_one():
    """hwc/serve/app.py: `ids` starts at 0 and counts up by 1; the page's id `me` is that count, it is `you` in hello and the page table's key."""
    src = (Path(hwc.__file__).parent / "serve/app.py").read_text()
    assert re.search(r"self\.ids\s*=\s*0\b", src)
    assert re.search(r"self\.ids\s*\+=\s*1\b", src)
    assert re.search(r"me\s*=\s*self\.ids\b", src)
    assert re.search(r'"you"\s*:\s*me\b', src)


def test_lease_holder_is_a_page_id_or_none():
    """hwc/serve/lease.py: `holder` starts as None and is set only from the page id a command arrives with (take, hand)."""
    src = (Path(hwc.__file__).parent / "serve/lease.py").read_text()
    assert re.search(r"self\.holder\s*=\s*None\b", src)
    assert re.search(r"self\.holder,\s*self\.last\s*=\s*page\b", src)
    assert src.count("self.holder, self.last = page") == 2  # take and hand: both take a page id, nothing else


def test_host_passes_the_holder_through_as_driver_and_lease_holder():
    """host/session/leasing.py: frame.driver is the lease's holder (None when no lease or nobody holds it); lease_frame carries it too."""
    src = (ROOT / "host/session/leasing.py").read_text()
    assert "return None if lease is None else lease.holder" in src
    assert '"holder": lease.holder' in src
