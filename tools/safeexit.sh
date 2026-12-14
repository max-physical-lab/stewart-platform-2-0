# Sourced (`. tools/safeexit.sh`, not run) by a REAL bench script right after it cds into the release: the script's one way out (SC8, #1110).
# On ANY exit (success, failure, `exit N`, SIGTERM/SIGINT/SIGHUP) the end state goes to the hub's idle park, its single owner:
# `park --after 20`, sent exactly once. Scripts never send home/park/release themselves. The script's exit code is kept (a signal
# exits 128+N). The client runs from the release this file lives in, so a deployed copy talks through that release's own client.
# bash only (BASH_SOURCE): the drill scripts are run with bash. The caller sets the release's environment first (UV_PROJECT_ENVIRONMENT:
# a deploy's venv is outside the release, so a bare `uv run` there finds no numpy); the park inherits it.
# While the park is being sent a second signal is ignored, by the script and by the client it starts (an ignored signal stays ignored
# across exec), so a second Ctrl-C cannot cut the park short (#1153). A park the hub did not confirm (the client's codes, host/client/envelope.py:
# 2 refused, e.g. the machine off or in a fault; 3 timeout; 4 no connection) is said on stderr, and a script that would have exited 0 exits
# with the client's code instead: the hold then parks after its own wait (host/served/idlepark.py PARK_AFTER), not after 20 s.

sp2_safe_exit_release=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)

sp2_safe_exit() {
  local rc=$? park
  trap '' INT TERM HUP
  trap - EXIT
  # the reply goes to stderr for the log (the whole document, #997); only whether the park took effect is read: the client's exit code
  (cd "$sp2_safe_exit_release" && PYTHONPATH="$PWD" uv run --frozen --no-sync python -m host.client --hub real --timeout 10 park --after 20 --full 1>&2)
  park=$?
  if [ "$park" -ne 0 ]; then
    echo "safeexit: the hub did not confirm \`park --after 20\` (client exit $park: 2 refused, 3 timeout, 4 no connection; the reply above says why)" >&2
    [ "$rc" -eq 0 ] && rc=$park
  fi
  exit "$rc"
}

trap sp2_safe_exit EXIT
trap 'exit 143' TERM
trap 'exit 130' INT
trap 'exit 129' HUP
