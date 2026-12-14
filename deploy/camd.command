#!/bin/zsh -l
# Installed at ~/sp2-state/camd.command on felix (deploy/camd.command is its source): a live deploy copies it there when they differ
# (deploy/hooks/launcher.sh, #548). Started once and at every login by:
#   osascript -e 'tell application "System Events" to make login item at end with properties {path:"/Users/chenliangyu/sp2-state/camd.command", hidden:false}' && open ~/sp2-state/camd.command
# camd, inside Terminal.app: the camera (TCC) is granted to Terminal, not to ssh or launchd. A login item opens this at every login
# (System Settings > General > Login Items). The loop restarts camd when it exits (a camera unplugged, a crash) and each start runs
# from the real deploy of that moment (~/deploy/real -> sp2-<sha>, deploy/sp2-host.sh camd: felix's tailnet address, deploy/ops.json).
# The loop reads this file again at every restart: each pass is a fresh `zsh` on this file with --once, so a rewritten file takes effect
# at camd's next restart. Only the `if` block at the top is the window's own copy: a window that started an older version keeps that loop
# until it is restarted (the deploy says so when the file changed).
# One camd: a second copy of this window waits while the port is taken.
# Logs: stdout and the loop's own lines in logs/camd.out.log, stderr in logs/camd.err.log. Both are in the state's logs/: backup.sh rotates
# logs/*.log daily and service-host.sh rotates camd's two at each start (#547). Crash reports read camd.err.log (#438 was filed with an
# empty log because stderr went to camd.out.log). The exit status is read before anything else runs: `$?` inside the echo's "$(date)"
# was always 0 (12-07: "camd exited 0" for a status-2 crash).
if [ "${1:-}" != --once ]; then
  while true; do
    zsh "$0" --once
    sleep 5
  done
fi
# the service's environment is its own (launchd gives one nothing either): a window opened from a job or a checkout's shell hands down theirs (#1190)
unset -m 'HWC_*' 'SP2_*' 'JOBDESK_*' 'UV_*' VIRTUAL_ENV
if lsof -nP -iTCP:8751 -sTCP:LISTEN >/dev/null 2>&1; then exit 0; fi
echo "$(date "+%F %T") camd start ($(readlink ~/deploy/real))" >> ~/sp2-state/logs/camd.out.log
(cd ~/deploy/real && sh deploy/sp2-host.sh camd) >> ~/sp2-state/logs/camd.out.log 2>> ~/sp2-state/logs/camd.err.log
rc=$?
echo "$(date "+%F %T") camd exited $rc; again in 5 s" >> ~/sp2-state/logs/camd.out.log
