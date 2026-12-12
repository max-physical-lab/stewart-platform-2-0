"""A failed run in a checkout without the built assets names the files and the command (tests/built.py missing_note, tests/conftest.py)."""

from tests import built


def test_the_note_names_what_is_missing_and_how_to_build_it(tmp_path, monkeypatch):
    monkeypatch.setattr(built, "ASSETS", tmp_path)
    note = built.missing_note()
    assert note is not None
    assert all(name in note for name in built.CORE) and "npm run bootstrap" in note and "npm run assets" in note
    for name in built.CORE:
        (tmp_path / name).write_text("")
    assert built.missing_note() is None
