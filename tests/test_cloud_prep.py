"""tools/cloud-prep.sh, the batch box's start-up rules (X55: a needrestart run after an unattended upgrade SIGTERMed a running
sp2-job-* unit and the job reran from zero). Here there is no systemd and no apt: the override path and the boot stamp are
redirected, so the script's own steps are what is tested. The override is written and checked; `check` fails loudly without it;
`prep` stops at the apt timers (no systemd here), which is the failure a box must not hide."""

import os
import subprocess

from cloud_env import TOOLS

PREP = TOOLS / "cloud-prep.sh"
RULE = '$nrconf{override_rc}{qr(^sp2-job-)} = 0;\n'


def _run(tmp_path, mode):
    env = {"PATH": os.environ["PATH"], "SUDO": "", "SP2_NEEDRESTART_CONF": str(tmp_path / "sp2-jobs.conf"),
           "SP2_PREP_STAMP": str(tmp_path / "stamp")}
    return subprocess.run(["sh", str(PREP), mode], env=env, capture_output=True, text=True)


def test_check_fails_loudly_without_the_override(tmp_path):
    r = _run(tmp_path, "check")
    assert r.returncode == 1 and "MISSING needrestart override" in r.stderr, r.stderr


def test_check_fails_when_the_file_lacks_the_job_unit_rule(tmp_path):
    (tmp_path / "sp2-jobs.conf").write_text("$nrconf{override_rc}{qr(^other-)} = 0;\n")
    r = _run(tmp_path, "check")
    assert r.returncode == 1 and "MISSING" in r.stderr, r.stderr


def test_prep_writes_the_override_then_stops_at_the_masked_timers(tmp_path):
    r = _run(tmp_path, "prep")
    assert (tmp_path / "sp2-jobs.conf").read_text().endswith(RULE)
    assert r.returncode == 1 and "apt-daily.timer is not masked" in r.stderr, (r.stdout, r.stderr)
    assert _run(tmp_path, "check").returncode == 0  # the override is in place for the next job's check
