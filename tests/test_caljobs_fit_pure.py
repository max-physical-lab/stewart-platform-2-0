"""calrun.fit's command (host/calrun/caljobs.py fit_argv), pure: the step is checked, the command runs the module's entry point under lane.sh with the
recording directories after the step. No job is started here."""

import pytest

from host.calrun import caljobs


def test_each_step_runs_its_module_under_lane_sh():
    argv = caljobs.fit_argv("selfcal", ["/d/a"])
    assert argv[:2] == ["sh", "tools/lane.sh"] and "host.calrun.boardcal" in argv and argv[-2:] == ["selfcal", "/d/a"]
    assert "host.calrun.skipwatch" in caljobs.fit_argv("baseline", ["/d/b"])
    assert caljobs.fit_argv("lens", ["/d/c", "/d/d"])[-3:] == ["lens", "/d/c", "/d/d"]


def test_an_unknown_step_is_refused():
    with pytest.raises(ValueError, match="step"):
        caljobs.fit_argv("level", ["/d"])


def test_the_recs_are_names_not_paths():
    with pytest.raises(ValueError, match="recs"):
        caljobs.fit("lens", "../etc")
    with pytest.raises(ValueError, match="recs"):
        caljobs.fit("lens", " , ")
