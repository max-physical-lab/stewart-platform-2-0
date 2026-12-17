"""CLAUDE.md rule 11 (a rewrite carries every measurement of the old implementation; #1276): each docs/parity/<name>.json maps every
measurement key, log kind and test of the old implementation to its counterpart in the new one. The gate fails on any key without a mapping,
a mapping whose text or test is gone, and a file the format does not describe. Format: docs/parity/README.md.

A key the old implementation measures but nobody listed is invisible here: the list is the owner's, reviewed when the rewrite is planned."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
PARITY = ROOT / "docs" / "parity"
SCHEMA = "parity/1"
KINDS = ("measurement", "log", "test")
SWITCH = ("pending", "switched")


def _has(root: Path, rel: str, text: str) -> str | None:
    path = root / rel
    if not path.is_file():
        return f"{rel} does not exist"
    if text not in path.read_text(errors="replace"):
        return f"{rel} no longer contains {text!r}"
    return None


def _test_defined(root: Path, spec: str) -> str | None:
    """`file::name` must exist: a `def` in a .py test, a `fn` in a Rust test (rtcore/…rs)."""
    file, _, name = spec.partition("::")
    if not name:
        return f"test {spec!r} must be file::name"
    path = root / file
    if not path.is_file():
        return f"test file {file} does not exist"
    keyword = "fn" if file.endswith(".rs") else "def"
    if not re.search(
        rf"^\s*(pub(\(\w+\))?\s+)?(async\s+)?{keyword} {re.escape(name)}\b", path.read_text(errors="replace"), re.M
    ):
        return f"{file} defines no test {name}"
    return None


def _side(key: str, name: str, side: object, root: Path) -> str | None:
    """One side (old or new) of an item: its file must still contain its text."""
    if not isinstance(side, dict) or "file" not in side or "text" not in side:
        return f"{key}: unmapped (no {name}.file/{name}.text)"
    return (miss := _has(root, side["file"], side["text"])) and f"{key}: {name} side: {miss}"


def _open_item(key: str, item: dict, switch: object, root: Path) -> list[str]:
    """An item the rewrite has not mapped yet: reported by open_keys, never failed while pending; a switch with it open fails."""
    if switch != "pending":
        return [f"{key}: open while switch is {switch!r} (map it before switching)"]
    if item.get("new") is not None or item.get("test") is not None:
        return [f"{key}: an open item has new and test null"]
    return [p for p in [_side(key, "old", item.get("old"), root)] if p]


def _item_problems(item: object, switch: object, root: Path) -> list[str]:
    """The ways one item fails: its key, kind, new side, test, and (while pending) old side."""
    key = item.get("key") if isinstance(item, dict) else None
    if not isinstance(item, dict) or not key:
        return ["an item has no key"]
    out = [] if item.get("kind") in KINDS else [f"{key}: kind must be one of {KINDS}"]
    if item.get("status") == "open":
        return out + _open_item(key, item, switch, root)
    if item.get("status") not in (None, "mapped"):
        out.append(f"{key}: status must be 'mapped' or 'open'")
    out += [p for p in [_side(key, "new", item.get("new"), root)] if p]
    test = item.get("test")
    if not isinstance(test, str):
        out.append(f"{key}: unmapped (no test)")
    elif (miss := _test_defined(root, test)) is not None:
        out.append(f"{key}: {miss}")
    if switch == "pending":
        out += [p for p in [_side(key, "old", item.get("old"), root)] if p]
    return out


def open_keys(spec: object) -> list[str]:
    """The keys the rewrite has not mapped yet (status open). They do not fail the gate while the switch is pending."""
    items = spec.get("items", []) if isinstance(spec, dict) else []
    return [it["key"] for it in items if isinstance(it, dict) and it.get("status") == "open"]


def problems(spec: object, root: Path = ROOT) -> list[str]:
    """Every way one parity file fails the format and its mappings. Empty means the file holds."""
    if not isinstance(spec, dict):
        return ["the file is not a JSON object"]
    out: list[str] = []
    if spec.get("schema") != SCHEMA:
        out.append(f"schema must be {SCHEMA!r}")
    switch = spec.get("switch")
    if switch not in SWITCH:
        out.append(f"switch must be one of {SWITCH}, not {switch!r}")
    items = spec.get("items")
    if not isinstance(items, list) or not items:
        return out + ["items must be a non-empty list"]
    keys = [it["key"] for it in items if isinstance(it, dict) and isinstance(it.get("key"), str)]
    out += [f"{k}: duplicate key" for k in sorted({k for k in keys if keys.count(k) > 1})]
    for item in items:
        out += _item_problems(item, switch, root)
    return out


FILES = sorted(PARITY.glob("*.json")) if PARITY.is_dir() else []


def test_every_parity_file_maps_every_measurement_to_a_passing_test():
    """Each docs/parity/*.json holds; with no file yet the gate has nothing to judge and passes. Open items are listed, not failed."""
    bad = {str(p.relative_to(ROOT)): problems(json.loads(p.read_text())) for p in FILES}
    assert not any(bad.values()), {k: v for k, v in bad.items() if v}


def test_open_items_are_listed_while_pending_and_fail_the_switch(world):
    assert open_keys(
        _spec(
            items=[
                {
                    "key": "m.b",
                    "kind": "log",
                    "status": "open",
                    "old": {"file": "old.py", "text": "OLD_A"},
                    "new": None,
                    "test": None,
                }
            ]
        )
    ) == ["m.b"]
    open_item = {
        "key": "m.b",
        "kind": "log",
        "status": "open",
        "old": {"file": "old.py", "text": "OLD_A"},
        "new": None,
        "test": None,
    }
    assert problems(_spec(items=[open_item]), world) == []
    assert any("open while switch" in p for p in problems(_spec(items=[open_item], switch="switched"), world))


def test_a_rust_test_counts_as_a_mapping(world):
    (world / "rtcore").mkdir()
    (world / "rtcore" / "accel.rs").write_text("#[test]\npub fn check_jump() {}\n")
    spec = _spec()
    spec["items"][0]["test"] = "rtcore/accel.rs::check_jump"
    assert problems(spec, world) == []


def _spec(**over) -> dict:
    base = {
        "schema": SCHEMA,
        "switch": "pending",
        "items": [
            {
                "key": "m.a",
                "kind": "measurement",
                "old": {"file": "old.py", "text": "OLD_A"},
                "new": {"file": "new.py", "text": "NEW_A"},
                "test": "tests/test_new.py::test_a",
            }
        ],
    }
    base.update(over)
    return base


@pytest.fixture
def world(tmp_path):
    (tmp_path / "old.py").write_text("OLD_A")
    (tmp_path / "new.py").write_text("NEW_A")
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_new.py").write_text("def test_a():\n    pass\n")
    return tmp_path


def test_a_complete_mapping_holds(world):
    assert problems(_spec(), world) == []


def test_an_unmapped_key_fails(world):
    spec = _spec()
    spec["items"][0].pop("test")
    assert any("unmapped (no test)" in p for p in problems(spec, world))


def test_a_mapping_whose_test_is_gone_fails(world):
    spec = _spec()
    spec["items"][0]["test"] = "tests/test_new.py::test_missing"
    assert any("defines no test test_missing" in p for p in problems(spec, world))


def test_the_old_side_must_still_exist_while_pending(world):
    (world / "old.py").write_text("removed")
    assert any("old side" in p for p in problems(_spec(), world))


def test_after_the_switch_only_the_new_side_is_checked(world):
    (world / "old.py").unlink()
    assert problems(_spec(switch="switched"), world) == []


def test_a_bad_file_is_refused(world):
    assert problems({"schema": "x"}, world)
    assert problems(_spec(items=[]), world)
