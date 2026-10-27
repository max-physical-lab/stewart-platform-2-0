"""tools/cloud-job.sh refuses a checkout that pins the private hwc repo: the lane box's deploy key reads only the stewart
repo, so `uv sync` there would stall on a git credential prompt. Until a read-only key for hw-console is on the box (a
user decision), the job fails at submit with the reason."""

from tests.test_cloud_job import Home

MESSAGE = "hwc is private: add a read-only deploy key for max-physical-lab/hw-console to the lane box (user decision) before the first cloud batch"
LOCK = 'version = 1\n[[package]]\nname = "hwc"\nsource = { git = "https://github.com/max-physical-lab/hw-console?rev=abc#abc" }\n'


def test_submit_refuses_a_checkout_that_pins_hwc(tmp_path):
    h = Home(tmp_path)
    (h.home / "jobs" / "j1" / "uv.lock").write_text(LOCK)
    r = h.job("submit", "j1", "1", "echo hi")
    assert r.returncode == 78 and MESSAGE in r.stderr and "SUBMITTED" not in r.stdout
    assert not (h.home / "jobs" / "j1.started").exists()  # nothing was queued


def test_the_key_on_the_box_is_acknowledged_by_a_marker_file(tmp_path):
    h = Home(tmp_path)
    (h.home / "jobs" / "j1" / "uv.lock").write_text(LOCK)
    (h.home / "hwc-readable").write_text("")  # (the ssh forwards no env: the box says it by a file)
    assert h.job("submit", "j1", "1", "echo hi").stdout.strip() == "SUBMITTED"
    assert h.wait_exit() == "EXIT 0"


def test_a_checkout_without_hwc_is_not_refused(tmp_path):
    h = Home(tmp_path)
    (h.home / "jobs" / "j1" / "uv.lock").write_text('version = 1\n[[package]]\nname = "numpy"\n')
    assert h.job("submit", "j1", "1", "echo hi").stdout.strip() == "SUBMITTED"
    assert h.wait_exit() == "EXIT 0"
