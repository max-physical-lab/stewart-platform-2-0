#!/bin/sh
# Piped over ssh (`ssh box 'sh -s -- [prep|check]' < tools/cloud-prep.sh`) on every box start and every `cloud-up`:
# the start-up rules of a batch box, idempotent. Run by tools/cloud-lib.sh (cloud_start after cloud-boot.sh; cloud_resume
# after a restart; cloud_prep) and by tools/cloud-up.sh (the box is already up; --check before each job).
#   1. needrestart must not restart a running sp2-job-* unit. 2026-11-29 (X55): an unattended upgrade restarted a job's unit
#      (SIGTERM, rc 143) and the job ran again from zero: 26 min of box time lost. The override is in /etc/needrestart/conf.d.
#   2. apt's timers are masked for the box's life: patches land at a box start (rule 3), never under a running job.
#   3. one apt upgrade per boot, before the first job. Skipped while a sp2-job-* unit runs (the next `cloud-up` retries it).
#   check: rule 1 only, the cheap test a job waits for (cloud-up --check): exits 1 with a loud line when the override is missing.
# SP2_NEEDRESTART_CONF, SP2_PREP_STAMP and SUDO exist for the tests (tests/test_cloud_prep.py).
set -eu
SUDO=${SUDO-sudo}
conf=${SP2_NEEDRESTART_CONF:-/etc/needrestart/conf.d/sp2-jobs.conf}
stamp=${SP2_PREP_STAMP:-/var/lib/sp2-prep-boot}
mode=${1:-prep}

override_ok() {  # the file exists, is perl (needrestart reads it as perl), and carries the job-unit rule
  [ -s "$conf" ] && grep -qF 'override_rc}{qr(^sp2-job-)} = 0;' "$conf" && perl -c "$conf" >/dev/null 2>&1
}

if [ "$mode" = check ]; then
  override_ok || { echo "prep: MISSING needrestart override $conf (a restart would kill a running sp2-job-* unit): run tools/cloud-prep.sh on the box" >&2; exit 1; }
  exit 0
fi

# 1. the override (written only when it differs)
$SUDO mkdir -p "$(dirname "$conf")"
tmp=$(mktemp)
cat > "$tmp" <<'EOF'
# sp2 batch box (tools/cloud-prep.sh): never restart a running sp2-job-* unit; its job would be SIGTERMed and rerun from zero
$nrconf{override_rc}{qr(^sp2-job-)} = 0;
EOF
cmp -s "$tmp" "$conf" 2>/dev/null || { $SUDO install -m 644 "$tmp" "$conf"; echo "prep: wrote $conf"; }
rm -f "$tmp"
override_ok || { echo "prep: FAILED: $conf does not hold the job-unit rule" >&2; exit 1; }

# 2. apt's timers, masked (a masked unit is not started again by anything, apt's own dependencies included)
$SUDO systemctl mask --now apt-daily.timer apt-daily-upgrade.timer >/dev/null 2>&1 || :
for u in apt-daily.timer apt-daily-upgrade.timer; do
  [ "$(systemctl is-enabled "$u" 2>/dev/null || :)" = masked ] || { echo "prep: FAILED: $u is not masked" >&2; exit 1; }
done

# 3. one upgrade per boot, before the first job
boot=$(cat /proc/sys/kernel/random/boot_id)
if [ "$(cat "$stamp" 2>/dev/null || :)" = "$boot" ]; then
  echo "prep: apt already upgraded this boot"
elif systemctl list-units 'sp2-job-*' --state=active,activating --no-legend --plain 2>/dev/null | grep -q .; then
  echo "prep: a job is running; the apt upgrade waits for the next idle cloud-up"
else
  # best effort: a mirror outage or a dpkg lock held by a boot-time apt run must not fail the box (rules 1 and 2 are fatal)
  t0=$(date +%s); apt="$SUDO env DEBIAN_FRONTEND=noninteractive apt-get -o DPkg::Lock::Timeout=600"
  if $apt -qq update && $apt -y -qq -o Dpkg::Options::=--force-confdef -o Dpkg::Options::=--force-confold upgrade >/dev/null; then
    echo "$boot" | $SUDO tee "$stamp" >/dev/null
    echo "prep: apt upgraded in $(($(date +%s) - t0)) s"
  else
    echo "prep: WARN apt upgrade failed (mirror or dpkg lock; see the apt output above), retried at the next cloud-up" >&2
  fi
fi
echo "prep: done"
