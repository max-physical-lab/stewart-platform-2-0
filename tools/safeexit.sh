# Sourced (`. tools/safeexit.sh`, not run) by a REAL bench script right after it cds into the release: the script's one way out (SC8, #1110).
# On ANY exit (success, failure, `exit N`, SIGTERM/SIGINT/SIGHUP) the end state goes to the hub's idle park, its single owner:
# `park --after 20`, sent exactly once. Scripts never send home/park/release themselves. The script's exit code is kept (a signal
# exits 128+N). The client runs from the release this file lives in, so a deployed copy talks through that release's own client.
# bash only (BASH_SOURCE): the drill scripts are run with bash. The caller sets the release's environment first (UV_PROJECT_ENVIRONMENT:
# a deploy's venv is outside the release, so a bare `uv run` there finds no numpy); the park inherits it.

sp2_safe_exit_release=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)

sp2_safe_exit() {
  local rc=$?
  trap - EXIT TERM INT HUP
  # the reply goes to stderr for the log (the whole document, #997); only the park being sent matters, its answer is not read
  (cd "$sp2_safe_exit_release" && PYTHONPATH="$PWD" uv run --frozen --no-sync python -m host.client --hub real park --after 20 --full 1>&2) || true
  exit "$rc"
}

trap sp2_safe_exit EXIT
trap 'exit 143' TERM
trap 'exit 130' INT
trap 'exit 129' HUP
