"""deploy/storage-policy.json is the one place that says what keeps what: every retention rule, state-dir folder and named tool has a row."""

from __future__ import annotations

import re
from pathlib import Path

from core import paths, storage

LAYERS = {"kept", "regenerable", "working", "garbage"}


def _first(glob: str) -> str:
    return glob.split("/", 1)[0]


def test_every_row_has_a_known_layer_and_the_catch_all_comes_last():
    doc = storage.policy()
    assert set(doc["layers"]) == LAYERS
    rows = doc["state"]["producers"]
    assert rows[-1]["path"] == "*" and [r["path"] for r in rows].count("*") == 1
    assert {r["layer"] for r in rows} | {r["layer"] for r in doc["elsewhere"]} <= LAYERS
    for r in rows:
        assert {"path", "layer", "real", "what", "hot", "offload", "enforcer"} <= set(r), r["path"]
        assert (r["layer"] == "kept") == (r["offload"] == "forever"), (
            f"{r['path']}: a kept record stays on the drive forever, nothing else does"
        )


def test_every_retention_rule_of_the_table_belongs_to_a_row_that_says_retain():
    rows = {r["path"]: r for r in storage.policy()["state"]["producers"]}
    for rule in paths.endpoints()["backup"]["retain"]:
        for glob in rule["glob"].split():
            row = storage.row_for(_first(glob), list(rows.values()))
            assert row["enforcer"] == "retain", (
                f"{glob}: retain.sh removes it, but policy row {row['path']!r} says enforcer {row['enforcer']!r}"
            )
    for glob in paths.endpoints()["backup"]["archive"]["globs"]:
        assert storage.row_for(_first(glob), list(rows.values()))["enforcer"] == "retain", glob


def test_every_retain_row_has_a_rule_in_the_table_and_real_data_is_kept_forever():
    table = (
        " ".join(r["glob"] for r in paths.endpoints()["backup"]["retain"])
        + " "
        + " ".join(paths.endpoints()["backup"]["archive"]["globs"])
    )
    for r in storage.policy()["state"]["producers"]:
        if r["enforcer"] == "retain":
            assert re.search(rf"(^| ){re.escape(_first(r['path']))}/", table), (
                f"{r['path']}: policy says retain, ops.json backup.retain has no rule for it"
            )
        if r["real"] and r["layer"] != "working":
            assert r["layer"] == "kept", f"{r['path']}: REAL data is kept (hot, then offload forever)"


def test_the_report_names_a_big_folder_that_only_the_catch_all_covers(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(storage, "UNOWNED_GB", 1e-5)  # 10 kB
    for name in ("board", "mystery"):
        (tmp_path / name).mkdir()
    (tmp_path / "board" / "f").write_bytes(b"x" * 100_000)  # big, but it has its own row
    (tmp_path / "mystery" / "f").write_bytes(b"x" * 100_000)
    (tmp_path / "note.txt").write_text("hi")
    lines = storage.report(tmp_path)
    assert any("mystery" in ln and "UNOWNED" in ln for ln in lines)
    assert not any("UNOWNED" in ln for ln in lines if " board " in ln or "note.txt" in ln)
