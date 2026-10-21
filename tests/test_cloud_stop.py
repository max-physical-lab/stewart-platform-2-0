"""The warm box stops instead of terminating: tools/cloud-up.sh starts a stopped box before it launches, a
lane launch is a persistent spot request that stops, --down stops and --terminate terminates, the ledger
bills running intervals plus a flat disk line, and tools/cloud-gc.sh keeps a box stopped < 24 h. A fake
`aws`/`ssh`/`curl` on PATH answers; nothing reaches AWS."""

import os
import subprocess
import time
from pathlib import Path

import pytest

TOOLS = Path(__file__).resolve().parent.parent / "tools"

FAKE_AWS = r'''#!/bin/bash
echo "$*" >> "$FAKE_DIR/aws.log"
case "$*" in
  *service-quotas*) echo "${FAKE_QUOTA:-32.0}" ;;
  *modify-instance-attribute*) [ -z "${FAKE_MODIFY_FAIL:-}" ] || { echo "An error occurred (UnsupportedOperation): ${FAKE_MODIFY_FAIL}" >&2; exit 254; } ;;
  *terminate-instances*) : > "$FAKE_DIR/terminated" ;;
  *"describe-instances --instance-ids"*"Instances[0].SpotInstanceRequestId"*) echo "${FAKE_SPOT_REQ-sir-1}" ;;
  *cancel-spot-instance-requests*) [ -z "${FAKE_CANCEL_FAIL:-}" ] || exit 254 ;;
  *"describe-spot-instance-requests --spot-instance-request-ids"*) echo "${FAKE_REQ_STATE:-cancelled}" ;;
  *"describe-instances --instance-ids"*"Instances[0].[InstanceType,InstanceLifecycle]"*) printf '%s\t%s\n' "${FAKE_TYPE:-c8g.8xlarge}" "${FAKE_LIFECYCLE:-spot}" ;;
  *describe-instance-types*) printf '%s\t%s\n' "${FAKE_VCPU:-}" "${FAKE_MIB:-}" ;;
  *"describe-instances --instance-ids"*PublicIpAddress*) echo "$FAKE_IP" ;;
  *"describe-instances --instance-ids"*) printf '%s\n' "$FAKE_ROW" ;;
  *"pending,running,stopping,stopped"*) printf '%s\n' "${FAKE_ACTIVE:-}" ;;
  *"Values=pending,running"*) printf '%s\n' "${FAKE_RUNNING:-}" ;;
  *"Values=running"*) printf '%s\n' "${FAKE_LANE_ROW:-}" ;;
  *"Values=stopped,stopping"*) [ -e "$FAKE_DIR/terminated" ] || printf '%s\n' "${FAKE_STOPPED:-}" ;;
  *describe-security-groups*) if [ -n "${FAKE_DOOR_GATE:-}" ]; then [ ! -e "$FAKE_DIR/door-open" ] || echo 198.51.100.7/32; else echo 198.51.100.7/32; fi ;;
  *authorize-security-group-ingress*) : > "$FAKE_DIR/door-open" ;;
  *start-instances*) [ -z "${FAKE_START_FAIL:-}" ] || { echo "${FAKE_START_FAIL_MSG:-InsufficientInstanceCapacity}" >&2; exit 254; } ;;
  *run-instances*) [ -z "${FAKE_RUN_ERR:-}" ] || { echo "$FAKE_RUN_ERR" >&2; exit 254; }; echo i-new ;;
  *describe-spot-instance-requests*) printf '%s\n' "${FAKE_REQS:-}" ;;
esac
exit 0
'''


# `sh -s -- busy x` asks the box whether it is busy: FAKE_BUSY (a line) = yes, exit 0; FAKE_BUSY_RC (default 1) = free; 255 = unreachable.
FAKE_SSH = r'''#!/bin/sh
echo "$*" >> "$FAKE_DIR/ssh.log"
# FAKE_DOOR_GATE: the box answers only once the security group names this caller (an `authorize` was seen); FAKE_SSH_FAIL: ssh always fails
[ -z "${FAKE_DOOR_GATE:-}" ] || [ -e "$FAKE_DIR/door-open" ] || exit 255
[ -z "${FAKE_SSH_FAIL:-}" ] || exit 255
cat >/dev/null
# FAKE_BUSY_FLAKY: the first ask whether the box is busy gets no answer (255), the next ones the normal one
case "$*" in *"-- busy"*) if [ -n "${FAKE_BUSY_FLAKY:-}" ] && [ ! -e "$FAKE_DIR/flaky" ]; then : > "$FAKE_DIR/flaky"; exit 255; fi ;; esac
case "$*" in *"-- busy"*) [ -z "${FAKE_BUSY:-}" ] || { echo "$FAKE_BUSY"; exit 0; }; exit "${FAKE_BUSY_RC:-1}" ;; esac
exit 0
'''

LANE = "i-lane\t192.0.2.5\t2026-10-20T01:00:00.000Z"


class Env:
    def __init__(self, tmp: Path, **fake):
        self.tmp = tmp
        bin_ = tmp / "bin"
        bin_.mkdir()
        for name, body in (("aws", FAKE_AWS), ("ssh", FAKE_SSH), ("curl", "#!/bin/sh\necho 198.51.100.7\n")):
            (bin_ / name).write_text(body)
            (bin_ / name).chmod(0o755)
        (tmp / "home" / ".secrets").mkdir(parents=True)
        (tmp / "home" / ".secrets" / "sp2-cloud.pem").write_text("k")
        (tmp / "fake").mkdir()
        self.state = tmp / "state"
        self.env = {k: v for k, v in os.environ.items() if not k.startswith(("SP2_", "FAKE_", "CLOUD_"))} | {
            "HOME": str(tmp / "home"), "PATH": f"{bin_}:{os.environ['PATH']}", "TMPDIR": str(tmp),
            "SP2_CLOUD_STATE": str(self.state), "FAKE_DIR": str(tmp / "fake"), "FAKE_IP": "203.0.113.9",
            "SP2_CLOUD_SSH_POLL": "0", "SP2_GUARD_ROOTS": str(tmp / "no-checkout")} | fake

    def run(self, script: str, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run(["bash", str(TOOLS / script), *args], env=self.env, capture_output=True, text=True, timeout=60)

    def calls(self) -> list[str]:
        p = self.tmp / "fake" / "aws.log"
        return p.read_text().splitlines() if p.exists() else []

    def ssh_calls(self) -> list[str]:
        p = self.tmp / "fake" / "ssh.log"
        return p.read_text().splitlines() if p.exists() else []

    def called(self, verb: str) -> list[str]:
        return [c for c in self.calls() if verb in c.split()[:2]]


def test_a_stopped_box_is_started_not_replaced(tmp_path):
    e = Env(tmp_path, FAKE_STOPPED="2026-10-20T01:00:00.000Z\ti-old\tstopped")
    e.state.mkdir()
    (e.state / "ledger").write_text("i-old 1000 2000 2000\n")  # an earlier running interval of the same box
    r = e.run("cloud-up.sh")
    assert r.returncode == 0, r.stderr
    assert e.called("start-instances") and not e.called("run-instances"), e.calls()
    assert (e.state / "lane").read_text().split() == ["i-old", "203.0.113.9"]  # the new IP
    lines = (e.state / "ledger").read_text().splitlines()
    assert len(lines) == 2 and lines[0] == "i-old 1000 2000 2000" and lines[1].split()[:3][0] == "i-old" and lines[1].split()[2] == "0"


def test_a_start_that_fails_launches_a_persistent_stopping_lane_box(tmp_path):
    e = Env(tmp_path, FAKE_STOPPED="2026-10-20T01:00:00.000Z\ti-old\tstopped", FAKE_START_FAIL="1")
    r = e.run("cloud-up.sh")
    assert r.returncode == 0 and "launching a new box" in r.stderr, r.stderr
    launch = e.called("run-instances")[0]
    assert "SpotInstanceType=persistent,InstanceInterruptionBehavior=stop" in launch
    assert "--instance-initiated-shutdown-behavior stop" in launch


def test_a_stopped_box_that_cannot_start_for_the_quota_does_not_get_a_second_lane_box_beside_it(tmp_path):
    """Found in the real e2e: the stopped c8g.8xlarge could not start (MaxSpotInstanceCountExceeded) and cloud-up launched a smaller box beside it,
    leaving two stopped lane boxes. The quota is not capacity: fail (the batch's give-up reads the quota error), launch nothing."""
    msg = "An error occurred (MaxSpotInstanceCountExceeded) when calling the StartInstances operation"
    e = Env(tmp_path, FAKE_STOPPED="2026-10-20T01:00:00.000Z\ti-old\tstopped", FAKE_START_FAIL="1", FAKE_START_FAIL_MSG=msg)
    r = e.run("cloud-up.sh")
    assert r.returncode == 1 and "not launching a second lane box" in r.stderr and "MaxSpotInstanceCountExceeded" in r.stderr, (r.stdout, r.stderr)
    assert not e.called("run-instances"), e.calls()


def test_on_demand_lane_boxes_stop_too_and_oneshot_boxes_terminate(tmp_path):
    e = Env(tmp_path)
    assert e.run("cloud-up.sh", "--on-demand").returncode == 0
    assert "--instance-initiated-shutdown-behavior stop" in e.called("run-instances")[0]
    assert "--instance-market-options" not in e.called("run-instances")[0]
    e2 = Env(tmp_path / "two" if (tmp_path / "two").mkdir() is None else tmp_path)
    ud = tmp_path / "ud"
    script = f'. {TOOLS}/cloud-lib.sh; cloud_launch spot c8g.large oneshot {ud} x'
    ud.write_text("#!/bin/sh\n")
    r = subprocess.run(["bash", "-c", script], env=e2.env, capture_output=True, text=True)
    launch = [c for c in e2.calls() if "run-instances" in c][0]
    assert "SpotInstanceType=one-time,InstanceInterruptionBehavior=terminate" in launch, r.stderr
    assert "--instance-initiated-shutdown-behavior terminate" in launch


@pytest.mark.parametrize(("flag", "verb"), [("--down", "stop-instances"), ("--terminate", "terminate-instances")])
def test_down_stops_and_terminate_terminates(tmp_path, flag, verb):
    e = Env(tmp_path, FAKE_LANE_ROW="i-lane\t192.0.2.5\t2026-10-20T01:00:00.000Z")
    r = e.run("cloud-up.sh", flag)
    assert r.returncode == 0, r.stderr
    assert e.called(verb) and not e.called("stop-instances" if verb == "terminate-instances" else "terminate-instances"), e.calls()


def test_user_data_installs_persistent_units_so_a_restart_keeps_the_clocks(tmp_path):
    ud = tmp_path / "ud"
    e = Env(tmp_path)
    r = subprocess.run(["bash", "-c", f". {TOOLS}/cloud-lib.sh; cloud_userdata {ud} 240 5"], env=e.env, capture_output=True, text=True)
    text = ud.read_text()
    assert r.returncode == 0 and "sp2-cap.service" in text and "sp2-idle.service" in text, r.stderr
    assert "systemd-run" not in text and "echo 240 > /etc/sp2-max-min" in text and "WantedBy=multi-user.target" in text
    assert subprocess.run(["sh", "-n", str(ud)]).returncode == 0


def test_the_total_is_the_bill_then_the_ledger_after_it_plus_the_disk(tmp_path):
    """The spend is the TOTAL (no period): what AWS billed up to its `through`, then the ledger's running intervals after it at their
    rate, plus the stopped box's disk pro rata ($0.18 a day) from `through` (tools/cloud-bill.sh). A test's state never asks AWS."""
    e = Env(tmp_path)
    e.state.mkdir()
    now = int(time.time())
    cut = now - 6 * 3600
    (e.state / "ledger").write_text(f"i-a {cut - 7200} {cut - 3600} 0\ni-a {cut - 1800} {cut + 1800} 0\ni-a {cut + 10800} {cut + 14400} 0\n")
    env = e.env | {"CLOUD_RATE": "1"}
    spent = lambda: float(subprocess.run(["bash", "-c", f". {TOOLS}/cloud-state.sh; cloud_spent"], env=env, capture_output=True,
                                         text=True).stdout)
    assert abs(spent() - (3 + 0.18 * (now - (cut - 7200)) / 86400)) < 0.011  # no bill: the whole ledger, the disk from its first line
    (e.state / "billed").write_text(f"3.00 {cut} {now}\n")
    assert abs(spent() - (3 + 1.5 + 0.18 / 4)) < 0.011  # billed $3 to the cut, 1.5 h after it, 6 h of disk


def test_the_bill_comes_from_cost_explorer_only_when_asked_for_a_test_state(tmp_path):
    e = Env(tmp_path)
    e.state.mkdir()
    (tmp_path / "bin").mkdir(exist_ok=True)
    aws = tmp_path / "bin" / "aws"
    aws.write_text('#!/bin/sh\necho "$@" >> "$AWS_LOG"\necho "1.25"\necho "2.50"\n')
    aws.chmod(0o755)
    env = e.env | {"PATH": f"{tmp_path / 'bin'}:{os.environ['PATH']}", "AWS_LOG": str(tmp_path / "aws.log"), "CLOUD_BILL_START": "2026-01-01"}
    run = lambda extra: subprocess.run(["bash", "-c", f". {TOOLS}/cloud-state.sh; cloud_spent"], env=env | extra, capture_output=True, text=True)
    assert float(run({}).stdout) == 0 and not (tmp_path / "aws.log").exists()  # a test's SP2_CLOUD_STATE: no AWS
    assert float(run({"SP2_BILL": "1"}).stdout) == 3.75  # the months' usage summed (no ledger: nothing after it)
    args = (tmp_path / "aws.log").read_text()
    assert "ce get-cost-and-usage" in args and "Start=2026-01-01" in args and "RECORD_TYPE" in args
    run({"SP2_BILL": "1"})
    assert len((tmp_path / "aws.log").read_text().splitlines()) == 1  # cached for SP2_BILL_REFRESH_S (6 h)


def _gc(tmp_path, hours_ago):
    when = time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(time.time() - hours_ago * 3600))
    row = f"i-old\tc8g.8xlarge\tstopped\t2026-10-19T00:00:00.000Z\tspot\tlane\tUser initiated ({when} GMT)"
    e = Env(tmp_path, FAKE_ACTIVE="i-old", FAKE_ROW=row, FAKE_REQS="sr-1\ti-old")
    r = e.run("cloud-gc.sh")
    assert r.returncode == 0, r.stderr
    return e


def test_gc_keeps_a_lane_box_stopped_under_24_hours_and_its_request(tmp_path):
    e = _gc(tmp_path, 3)
    assert not e.called("terminate-instances") and not e.called("cancel-spot-instance-requests"), e.calls()


def test_gc_terminates_a_lane_box_stopped_over_24_hours_and_cancels_its_request(tmp_path):
    e = _gc(tmp_path, 30)
    assert e.called("terminate-instances") and e.called("cancel-spot-instance-requests"), e.calls()
