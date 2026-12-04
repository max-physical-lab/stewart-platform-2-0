"""`npm run space` keeps a motion space whose inputs are unchanged (space/pipeline.py unchanged): the hour-long search runs only
when the rig, catalog, joint tables, collision meshes' key or the search's constants move (space/signature.py assets_signature)."""

import json

from space import pipeline


def _doc(tmp_path, signature):
    out = tmp_path / "motion_space.json"
    out.write_text(json.dumps({"signature": signature}))
    return out


def test_a_space_from_the_same_inputs_is_kept(tmp_path, monkeypatch):
    tasks = tmp_path / "space_tasks.json"
    tasks.write_text("{}")
    monkeypatch.setattr(pipeline, "tasks_path", lambda: tasks)
    monkeypatch.setattr("space.signature.assets_signature", lambda assets: "abc")
    assert pipeline.unchanged(_doc(tmp_path, "abc"))


def test_moved_inputs_a_missing_tasks_record_or_a_bad_file_remake_it(tmp_path, monkeypatch):
    tasks = tmp_path / "space_tasks.json"
    monkeypatch.setattr(pipeline, "tasks_path", lambda: tasks)
    monkeypatch.setattr("space.signature.assets_signature", lambda assets: "abc")
    assert not pipeline.unchanged(_doc(tmp_path, "abc"))  # no tasks record: audit and calibrate need it
    tasks.write_text("{}")
    assert not pipeline.unchanged(_doc(tmp_path, "old"))  # the inputs moved
    (tmp_path / "motion_space.json").write_text("{not json")
    assert not pipeline.unchanged(tmp_path / "motion_space.json")
    assert not pipeline.unchanged(tmp_path / "missing.json")

    def refuses(assets):
        raise RuntimeError("no web/assets/rig.json: run `npm run assets`")

    monkeypatch.setattr("space.signature.assets_signature", refuses)
    assert not pipeline.unchanged(_doc(tmp_path, "abc"))
