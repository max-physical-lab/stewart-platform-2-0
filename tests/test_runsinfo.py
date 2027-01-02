"""GET /api/runs (host/tools/runsinfo.py): this hub's recorded runs and the machine kind it labels them with, for the routines page's data view."""

import asyncio
import json

from host.tools import runsinfo


def test_the_catalogue_is_the_runs_folders_bundles_labelled_with_the_hubs_kind(tmp_path, monkeypatch):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    (tmp_path / "runs").mkdir()
    (tmp_path / "runs" / "old.json").write_text(
        "{}"
    )  # a run recorded before the manifests: listed from what its files say
    resp = asyncio.run(runsinfo.handler("emu")(None))  # type: ignore[arg-type]  # the handler never reads the request
    got = json.loads(resp.body)
    assert got["schema"] == runsinfo.SCHEMA == "sp2.runs/1" and got["kind"] == "emu"
    assert [(r["name"], r.get("legacy")) for r in got["runs"]] == [("old", True)]


def test_the_handler_answers_json_off_the_event_loop(tmp_path, monkeypatch):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    resp = asyncio.run(runsinfo.handler("real")(None))  # type: ignore[arg-type]  # the handler never reads the request
    assert resp.status == 200 and json.loads(resp.body)["kind"] == "real" and json.loads(resp.body)["runs"] == []
