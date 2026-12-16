"""calrun.fit's command (host/calrun/caljobs.py fit_argv), pure: the step is checked, the command runs the module's entry point under lane.sh with the
recording directories after the step. No job is started here: lane.sh is run on the command's own head with `true` as the job."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

from host.calrun import caljobs

ROOT = Path(__file__).resolve().parents[1]


def test_each_step_runs_its_module_under_lane_sh():
    argv = caljobs.fit_argv("selfcal", ["/d/a"])
    assert argv[:2] == ["sh", "tools/lane.sh"] and "host.calrun.boardcal" in argv and argv[-2:] == ["selfcal", "/d/a"]
    assert "host.calrun.skipwatch" in caljobs.fit_argv("baseline", ["/d/b"])
    assert caljobs.fit_argv("lens", ["/d/c", "/d/d"])[-3:] == ["lens", "/d/c", "/d/d"]
    # the stickers fit stores as the job (its CLI alone is a dry run)
    assert caljobs.fit_argv("stickers", ["/d/e"])[-4:] == ["-m", "host.cal.stickerfit", "--write", "/d/e"]


def test_an_unknown_step_is_refused():
    with pytest.raises(ValueError, match="step"):
        caljobs.fit_argv("level", ["/d"])


def test_the_recs_are_names_not_paths():
    with pytest.raises(ValueError, match="recs"):
        caljobs.fit("lens", "../etc")
    with pytest.raises(ValueError, match="recs"):
        caljobs.fit("lens", " , ")


@pytest.mark.parametrize(
    "argv", [caljobs.fit_argv("selfcal", ["/d/a"]), caljobs.step_argv("validate", "/d/b")], ids=["fit", "step"]
)
def test_lane_sh_takes_the_command_head(argv):
    """The hub starts these: a head lane.sh refuses fails every fit (5ef61fa70 tightened the order, the hub's two heads kept the old one)."""
    env = os.environ | {
        "SP2_PLAT_OS": "linux",
        "SP2_JOBDESK": "/nonexistent",
        "SP2_NO_STAGES": "1",
        "SP2_LANE_MAIN": "1",
        "SP2_LANE_HELD": "",
    }
    r = subprocess.run(
        [*argv[: argv.index(sys.executable)], "true"], cwd=ROOT, env=env, capture_output=True, text=True, timeout=30
    )
    assert r.returncode == 0, r.stderr
