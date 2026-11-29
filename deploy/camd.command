#!/bin/zsh -l
# Installed at ~/sp2-state/camd.command on felix (deploy/camd.command is its source), started once and at every login by:
#   osascript -e 'tell application "System Events" to make login item at end with properties {path:"/Users/chenliangyu/sp2-state/camd.command", hidden:false}' && open ~/sp2-state/camd.command
# camd, inside Terminal.app: the camera (TCC) is granted to Terminal, not to ssh or launchd. A login item opens this at every login
# (System Settings > General > Login Items). The loop restarts camd when it exits (a camera unplugged, a crash) and each start runs
# from the real deploy of that moment (~/deploy/real -> sp2-<sha>, deploy/sp2-host.sh camd: loopback, deploy/endpoints.json).
# One camd: a second copy of this window waits while the port is taken.
while true; do
  if lsof -nP -iTCP:8751 -sTCP:LISTEN >/dev/null 2>&1; then sleep 5; continue; fi
  echo "$(date "+%F %T") camd start ($(readlink ~/deploy/real))" >> ~/sp2-state/logs/camd.out.log
  (cd ~/deploy/real && sh deploy/sp2-host.sh camd) >> ~/sp2-state/logs/camd.out.log 2>&1
  echo "$(date "+%F %T") camd exited $?; again in 5 s" >> ~/sp2-state/logs/camd.out.log
  sleep 5
done
