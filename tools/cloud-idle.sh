#!/bin/sh
# On the warm box (tools/cloud-up.sh puts it in user-data, run by the sp2-idle systemd unit as root): shut
# down (which stops a lane box, keeping its disk; tools/cloud-lib.sh) once it has been idle for the minutes in
# /etc/sp2-idle-min. Checked every 30 s. A job is activity: a lease (a cloud-batch run holding the box between its jobs), a running sp2-job-* systemd unit (tools/cloud-job.sh runs
# jobs detached, so no ssh need be open) or a process under ~/jobs. With no job the box counts as IDLE when
#   no ssh session is open, OR
#   (CPU idle >= 97 % since the last check AND network rx < 2 MB/min).
# A bare "ssh is open" is no longer activity: on 2026-10-20 a stalled upload kept ssh open for 2 h while the
# box sat at 99.99 % idle (sar), at $0.67/h. Hard rule: with no job process for 15 minutes the box shuts
# down even with ssh sessions open (a forwarded job always has one: a ship, a wait, a copy-back is minutes).
# The thresholds and sources are overridable for tests/test_cloud_idle.py (SP2_IDLE_*).
min=$(cat "${SP2_IDLE_MINFILE:-/etc/sp2-idle-min}")
tick=${SP2_IDLE_TICK:-30}               # seconds between checks
msecs=${SP2_IDLE_MIN_SECS:-60}          # seconds in a "minute" (tests shrink it)
nojob_max=${SP2_IDLE_NOJOB_SECS:-900}   # no job process this long: shut down regardless of ssh
cpu_min=${SP2_IDLE_CPU_PCT:-97}
rx_max=${SP2_IDLE_RX_PER_MIN:-2000000}
proc=${SP2_PROC:-/proc}
jobs_dir=${SP2_IDLE_JOBS:-/home/ubuntu/jobs}
down=${SP2_IDLE_SHUTDOWN:-shutdown -h now}
lease_dir=${SP2_IDLE_LEASE:-/home/ubuntu/lease}   # a cloud-batch run renews a file here every minute while it holds the box
lease_min=${SP2_IDLE_LEASE_MIN:-10}                # minutes a lease stays fresh (a dead batch's lease ends the hold)

ssh_open() {
  if [ -n "${SP2_IDLE_SSH:-}" ]; then [ "$(cat "$SP2_IDLE_SSH")" -gt 0 ]; return; fi
  [ "$(ss -Htn state established '( sport = :22 )' | wc -l)" -gt 0 ]
}
job_running() {  # a sp2-job-* unit is active, or a process whose cwd is under ~/jobs (the job's own shell, its uv, python, node …)
  local c
  [ -z "$(find "$lease_dir" -type f -mmin "-$lease_min" 2>/dev/null)" ] || return 0
  if [ -n "${SP2_IDLE_UNITS:-}" ]; then [ -z "$(sh -c "$SP2_IDLE_UNITS")" ] || return 0  # (tests: a command that lists units)
  elif systemctl list-units 'sp2-job-*' --state=active,activating --no-legend --plain 2>/dev/null | grep -q .; then return 0; fi
  for c in "$proc"/[0-9]*/cwd; do
    case $(readlink "$c" 2>/dev/null) in "$jobs_dir"/*) return 0 ;; esac
  done
  return 1
}
cpu_sample() { awk '/^cpu /{ t = 0; for (i = 2; i <= NF; i++) t += $i; print $5 + $6, t; exit }' "$proc/stat"; }  # idle+iowait total
rx_sample() { awk 'NR > 2 { gsub(/:/, " "); if ($1 != "lo") s += $2 } END { print s + 0 }' "$proc/net/dev"; }

set -- $(cpu_sample); idle0=$1 tot0=$2
rx0=$(rx_sample)
idle_s=0 nojob_s=0
while sleep "$tick"; do
  set -- $(cpu_sample); idle1=$1 tot1=$2
  rx1=$(rx_sample)
  cpu_pct=100
  [ "$tot1" -le "$tot0" ] || cpu_pct=$(( 100 * (idle1 - idle0) / (tot1 - tot0) ))
  rx_min=$(( (rx1 - rx0) * msecs / tick ))
  idle0=$idle1 tot0=$tot1 rx0=$rx1
  if job_running; then nojob_s=0; job=1; else nojob_s=$((nojob_s + tick)); job=0; fi
  if [ "$job" = 0 ] && { ! ssh_open || { [ "$cpu_pct" -ge "$cpu_min" ] && [ "$rx_min" -lt "$rx_max" ]; }; }; then
    idle_s=$((idle_s + tick))
  else
    idle_s=0
  fi
  if [ "$nojob_s" -ge "$nojob_max" ]; then
    logger -t sp2-idle "no job process for $((nojob_s / msecs)) min: shutting down"; $down; exit 0
  fi
  if [ "$idle_s" -ge $((min * msecs)) ]; then
    logger -t sp2-idle "idle $min min (cpu ${cpu_pct}% idle, rx ${rx_min} B/min, job $job): shutting down"; $down; exit 0
  fi
done
