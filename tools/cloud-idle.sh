#!/bin/sh
# On the warm box (tools/cloud-up.sh puts it in user-data, started under
# systemd-run as root): shut down, which terminates it (instance-initiated
# shutdown = terminate), once nobody has had an ssh session open for the
# minutes in /etc/sp2-idle-min. A job, a sync and a copy-back all hold one
# (tools/cloud-run.sh); a client that drops closes it, and the job with it.
min=$(cat /etc/sp2-idle-min)
idle=0
while sleep 30; do
  if [ "$(ss -Htn state established '( sport = :22 )' | wc -l)" -gt 0 ]; then idle=0; else idle=$((idle + 30)); fi
  [ "$idle" -lt $((min * 60)) ] || { logger -t sp2-idle "idle $min min: shutting down"; shutdown -h now; exit 0; }
done
