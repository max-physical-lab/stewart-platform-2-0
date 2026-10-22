"""The fake `aws`, `ssh` and `curl` the cloud tests put on PATH, and Env, which runs a tools/ script against them."""

import os
import subprocess
from pathlib import Path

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
