"""A wider search (space/pipeline.py motion_space explorers, explore_n) writes
nowhere in web/assets, under any spelling of it: SEARCH versions the assets'
own search. Refused before the scene loads: no search runs here."""

import os

import pytest

from space.pipeline import in_assets, motion_space
from space.scene import ASSETS


def _spellings(tmp_path):
    yield ASSETS / "motion_space.json"
    yield ASSETS / "other.json"  # any file there, not only the doc
    yield ASSETS / ".." / ASSETS.name / "motion_space.json"
    yield os.path.relpath(ASSETS / "motion_space.json")
    (tmp_path / "link").symlink_to(ASSETS, target_is_directory=True)
    yield tmp_path / "link" / "motion_space.json"
    upper = ASSETS.with_name(ASSETS.name.upper())
    if upper.exists():  # a case-insensitive volume (APFS default)
        yield upper / "Motion_Space.json"
    try:
        os.link(ASSETS / "rig.json", tmp_path / "hard.json")
        yield tmp_path / "hard.json"
    except OSError:  # another volume: no hard link to test
        pass


def test_a_wider_search_writes_nowhere_in_the_assets(tmp_path):
    for p in _spellings(tmp_path):
        assert in_assets(p), p
        with pytest.raises(ValueError, match="nowhere in web/assets"):
            motion_space(1, out=p, explorers=7)
        with pytest.raises(ValueError, match="nowhere in web/assets"):  # the tasks file too
            motion_space(1, out=tmp_path / "wide.json", tasks_out=p, explore_n=401)
    assert not in_assets(tmp_path / "wide.json") and not in_assets(ASSETS.parent / "index.html")
