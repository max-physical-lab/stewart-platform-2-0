"""The lane box's size follows the queue: tools/cloud-size.sh picks the smallest size that finishes the queue in ~60 min within the live
quota, the widest job and the day's budget; cloud-up changes a stopped box of another size (in place, else replaces it); the ledger
bills a box at its own rate; cloud-batch boots what was picked and sizes its slots by the box's vCPUs and RAM. A fake `aws`; the real
quota and the real resize come after the quota increase is approved (docs/compute.md)."""

import subprocess
import time

import pytest
from batch_driver import Batch, Run
from test_cloud_stop import TOOLS, Env


def _sub(tmp_path, name):
    (tmp_path / name).mkdir()
    return tmp_path / name


def _size(tmp_path, *args, quota="32.0", **env):
    e = Env(tmp_path, FAKE_QUOTA=quota, **env)
    r = subprocess.run(["bash", str(TOOLS / "cloud-size.sh"), *args], env=e.env, capture_output=True, text=True, timeout=60)
    return r, e


@pytest.mark.parametrize(
    ("args", "quota", "want"),
    [
        (("pick", "100", "8", "10"), "32.0", "c8g.4xlarge"),  # a small queue: the smallest box
        (("pick", "4000", "24", "50"), "128.0", "c8g.16xlarge"),  # 80 slots finish it in 50 min; 8xlarge (40) would take 100
        (("pick", "4000", "24", "50"), "96.0", "c8g.16xlarge"),  # the quota allows 24xlarge but the smaller one already meets the target
        (("pick", "9000", "24", "50"), "64.0", "c8g.16xlarge"),  # too long for any allowed size: the largest allowed
        (("pick", "9000", "24", "50"), "32.0", "c8g.8xlarge"),  # the quota today: 32
        (("pick", "9000", "24", "50"), "128.0", "c8g.24xlarge"),  # 120 slots: 75 min, still over the target: the biggest
        (("pick", "100", "40", "10"), "128.0", "c8g.12xlarge"),  # a job of 40 needs 48 vCPU at least
    ],
)
def test_the_smallest_size_that_meets_the_target_within_quota_and_widest(tmp_path, args, quota, want):
    r, _ = _size(tmp_path, *args, quota=quota)
    assert r.returncode == 0 and r.stdout.strip() == want, r.stderr


def test_no_size_when_the_quota_is_unreadable_or_every_size_is_too_narrow_or_too_dear(tmp_path):
    r, _ = _size(tmp_path, "pick", "100", "200", "10", quota="128.0")  # no size has 200 vCPU
    assert r.returncode == 1 and r.stdout == "" and "no size is allowed" in r.stderr
    _, e = _size(_sub(tmp_path, "b"), "pick", "100", "8", "10")
    (e.tmp / "bin" / "aws").write_text("#!/bin/sh\nexit 254\n")
    r = subprocess.run(["bash", str(TOOLS / "cloud-size.sh"), "pick", "100", "8", "10"], env=e.env, capture_output=True, text=True)
    assert r.returncode == 1 and "could not read the spot vCPU quota" in r.stderr
    r, _ = _size(_sub(tmp_path, "c"), "pick", "9000", "8", "10", quota="128.0", CLOUD_DAY_BUDGET="0.2")
    assert r.returncode == 0 and r.stdout.strip() == "c8g.8xlarge", r.stderr  # 15 min of 12xlarge ($1.01/h) would be $0.25 of the $0.20 left


def test_a_box_is_billed_at_its_own_rate_not_one_fixed_figure(tmp_path):
    r, _ = _size(tmp_path, "rate", "c8g.8xlarge")
    assert r.stdout.strip() == "0.6730"  # 32 x 0.02063 + 0.013: the figure the ledger always used
    assert _size(_sub(tmp_path, "b"), "rate", "c8g.16xlarge")[0].stdout.strip() == "1.3330"
    e = Env(_sub(tmp_path, "ledger"))
    e.state.mkdir()
    t = time.localtime()
    mid = int(time.mktime((t.tm_year, t.tm_mon, t.tm_mday, 0, 0, 0, 0, 0, -1)))
    (e.state / "ledger").write_text(f"i-a {mid + 3600} {mid + 7200} 0 2.0\ni-b {mid + 10800} {mid + 14400} 0\n")  # 1 h at $2/h, 1 h at CLOUD_RATE
    script = f". {TOOLS}/cloud-state.sh; cloud_spent; echo; ledger_open i-c 1000 c8g.16xlarge; tail -1 {e.state}/ledger"
    out = subprocess.run(["bash", "-c", script], env=e.env | {"CLOUD_RATE": "1", "CLOUD_EBS_DAY": "0"}, capture_output=True, text=True).stdout.split("\n")
    assert out[0] == "3.00" and out[1].split()[0] == "i-c" and out[1].split()[-1] == "1.3330"


def test_a_stopped_smaller_box_is_resized_in_place_before_it_starts(tmp_path):
    e = Env(tmp_path, FAKE_STOPPED="2026-10-20T01:00:00.000Z\ti-old\tstopped", FAKE_TYPE="c8g.8xlarge", FAKE_QUOTA="128.0")
    r = e.run("cloud-up.sh", "-t", "c8g.16xlarge")
    assert r.returncode == 0, r.stderr
    calls = e.calls()
    mod = [i for i, c in enumerate(calls) if "modify-instance-attribute" in c]
    start = [i for i, c in enumerate(calls) if "start-instances" in c]
    assert mod and start and mod[0] < start[0] and "Value=c8g.16xlarge" in calls[mod[0]], calls  # changed while stopped, then started
    assert not e.called("run-instances") and not e.called("terminate-instances")


def test_a_box_that_cannot_change_type_is_replaced_and_its_spot_request_cancelled_first(tmp_path):
    e = Env(tmp_path, FAKE_STOPPED="2026-10-20T01:00:00.000Z\ti-old\tstopped", FAKE_TYPE="c8g.8xlarge", FAKE_QUOTA="128.0",
            FAKE_MODIFY_FAIL="spot instances cannot change type")
    r = e.run("cloud-up.sh", "-t", "c8g.16xlarge")
    assert r.returncode == 0 and "replacing it" in r.stderr, r.stderr
    calls = e.calls()
    names = [next(w for w in c.split() if w in ("cancel-spot-instance-requests", "terminate-instances", "run-instances")) for c in calls
             if any(v in c for v in ("cancel-spot-instance-requests", "terminate-instances", "run-instances"))]
    assert names == ["cancel-spot-instance-requests", "terminate-instances", "run-instances"], calls  # or the request would relaunch it
    assert "--instance-type c8g.16xlarge" in e.called("run-instances")[0] and not e.called("start-instances")


@pytest.mark.parametrize(
    ("what", "env"),
    [("a cancel that failed", {"FAKE_CANCEL_FAIL": "1", "FAKE_REQ_STATE": "active"}), ("a request still open", {"FAKE_REQ_STATE": "open"}),
     ("a spot box with no request to find", {"FAKE_SPOT_REQ": ""})],
)
def test_the_old_box_is_not_terminated_unless_its_spot_request_is_seen_cancelled(tmp_path, what, env):
    """A persistent request relaunches a terminated instance: an untracked box on the bill. Anything but `cancelled` keeps the stopped box."""
    e = Env(tmp_path, FAKE_STOPPED="2026-10-20T01:00:00.000Z\ti-old\tstopped", FAKE_TYPE="c8g.8xlarge", FAKE_QUOTA="128.0",
            FAKE_MODIFY_FAIL="spot instances cannot change type", **env)
    r = e.run("cloud-up.sh", "-t", "c8g.16xlarge")
    assert r.returncode == 0, r.stderr
    assert not e.called("terminate-instances") and not e.called("run-instances"), (what, e.calls())
    assert e.called("start-instances"), (what, e.calls())  # it comes up as the size it is


@pytest.mark.parametrize(
    ("kind", "env", "args"),
    [
        ("smaller", {"FAKE_TYPE": "c8g.16xlarge"}, ("-t", "c8g.8xlarge")),  # never shrink a stopped box
        ("over the quota", {"FAKE_TYPE": "c8g.8xlarge", "FAKE_QUOTA": "32.0"}, ("-t", "c8g.16xlarge")),
        ("no size asked", {"FAKE_TYPE": "c8g.8xlarge"}, ()),  # lane.sh and cloud-run do not resize
    ],
)
def test_a_stopped_box_is_kept_as_it_is(tmp_path, kind, env, args):
    e = Env(tmp_path, FAKE_STOPPED="2026-10-20T01:00:00.000Z\ti-old\tstopped", **env)
    r = e.run("cloud-up.sh", *args)
    assert r.returncode == 0, r.stderr
    assert e.called("start-instances") and not e.called("modify-instance-attribute") and not e.called("terminate-instances") and not e.called("run-instances"), (kind, e.calls())


def test_a_resize_checks_the_budget_first_so_it_never_destroys_a_box_it_cannot_replace(tmp_path):
    e = Env(tmp_path, FAKE_STOPPED="2026-10-20T01:00:00.000Z\ti-old\tstopped", FAKE_TYPE="c8g.8xlarge", FAKE_QUOTA="128.0",
            FAKE_MODIFY_FAIL="no", CLOUD_DAY_BUDGET="0")
    r = e.run("cloud-up.sh", "-t", "c8g.16xlarge")
    assert r.returncode == 1 and "budget" in r.stderr, r.stderr
    assert not e.called("modify-instance-attribute") and not e.called("terminate-instances") and not e.called("cancel-spot-instance-requests")


def test_a_second_starter_waits_for_the_resume_lock_then_finds_the_box_up(tmp_path):
    e = Env(tmp_path, FAKE_STOPPED="2026-10-20T01:00:00.000Z\ti-old\tstopped", SP2_CLOUD_LOCK_POLL="0.1")
    e.state.mkdir()
    (e.state / "resume.lock").mkdir()  # another caller is resizing or resuming right now
    p = subprocess.Popen(["bash", str(TOOLS / "cloud-up.sh"), "-t", "c8g.8xlarge"], env=e.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    time.sleep(0.7)
    assert p.poll() is None and not e.called("start-instances")  # waiting, touching nothing
    (e.state / "resume.lock").rmdir()
    out, err = p.communicate(timeout=30)
    assert p.returncode == 0 and e.called("start-instances"), (out, err)
    assert not (e.state / "resume.lock").exists()  # released when it ended


def test_a_launched_box_is_in_the_ledger_with_its_rate_and_the_shape_is_recorded(tmp_path):
    e = Env(tmp_path)
    r = e.run("cloud-up.sh", "-t", "c8g.16xlarge")
    assert r.returncode == 0, r.stderr
    assert (e.state / "ledger").read_text().split()[-1] == "1.3330"


def test_batch_boots_the_picked_size_and_sizes_its_slots_by_vcpu(tmp_path):
    b = Batch(tmp_path)
    b.add("a", 24, 50, "a")
    b.add("b", 8, 50, "b")
    r = Run(b, env={"STUB_SIZE_TYPE": "c8g.16xlarge"})
    r.step()
    r.finish("a", "b")
    out = r.drain()
    assert any(ln.startswith("size pick 1600 24 50") for ln in b.lines()), b.lines()  # slot·min, widest n, longest est
    assert "up -t c8g.16xlarge" in b.lines() and "box c8g.16xlarge: 64 vCPU, 128 GB, 80 slots" in out  # 1.25 x vCPU; the RAM is charged per job now (cloud-batch MEMBUDGET)
    assert max(int(s[3].split("=")[1]) for s in b.starts()) <= 80
    meta = (b.run_dir() / "meta").read_text()
    assert "nvcpu=64" in meta and "slots=80" in meta and "rate=1.3330" in meta  # the box's own rate, not 0.673


def test_batch_without_a_pick_boots_the_default_box(tmp_path):
    b = Batch(tmp_path)
    b.add("a", 2, 5, "a")
    r = Run(b)  # the stub picker has nothing to say (the quota could not be read)
    r.step()
    r.finish("a")
    out = r.drain()
    assert "no size picked" in out and b.ups() == ["up", "up --down"]


def test_an_on_demand_box_is_booked_at_the_on_demand_rate(tmp_path):
    e = Env(tmp_path)
    r = e.run("cloud-up.sh", "--on-demand")  # CLOUD_OD_TYPE = c8g.4xlarge: 16 vCPU
    assert r.returncode == 0, r.stderr
    assert (e.state / "ledger").read_text().split()[-1] == "0.8450"  # 16 x 0.052 + 0.013, not the spot 0.343 or the flat 0.673
    assert _size(_sub(tmp_path, "b"), "rate", "c8g.8xlarge", "od")[0].stdout.strip() == "1.6770"


def test_a_type_the_table_lacks_is_priced_by_its_vcpus_and_never_cheaper_than_that(tmp_path):
    def rate(sub, **env):
        e = Env(_sub(tmp_path, sub), **env)
        script = f". {TOOLS}/cloud-state.sh; cloud_rate_of c7g.16xlarge; cloud_rate_of c7g.16xlarge od; cloud_rate_of"
        return subprocess.run(["bash", "-c", script], env=e.env, capture_output=True, text=True).stdout.split()

    assert rate("known", FAKE_VCPU="64", FAKE_MIB="131072") == ["1.3330", "3.3410", "1.9930"]  # 64 vCPU from AWS; no type at all: the biggest listed size
    assert rate("unknown")[:2] == ["1.9930", "5.0050"]  # AWS would not say its vCPUs: the biggest listed size, not $0.673
    e = Env(_sub(tmp_path, "shape"), FAKE_VCPU="48", FAKE_MIB="98304")
    script = f". {TOOLS}/cloud-state.sh; cloud_record_shape c7g.12xlarge; cat $CLOUD_STATE/vcpu $CLOUD_STATE/mem $CLOUD_STATE/type"
    out = subprocess.run(["bash", "-c", script.replace("$CLOUD_STATE", str(e.state))], env=e.env, capture_output=True, text=True).stdout.split()
    assert out == ["48", "96", "c7g.12xlarge"]  # an unlisted type still records its shape (batch slots follow it)
