#!/bin/sh
# npm run test:changed [-- <base | a..b> [paths…] [--depth n]]: the manual scope check (docs/workflow.md 〈推送閘〉; the gate itself is lint, and
# tools/ship.sh runs this selection too). source/affected.py chooses the pytest files; `jobdesk test` runs them and every node test, one task
# per file, then the G474 C unit tests when a file under firmware/g474 changed. Only after all of it passed on fresh built products are the
# products recorded as tested.
#
#   npm run test:changed                      # this branch against origin/main
#   npm run test:changed -- HEAD^             # the last commit (a merge: what it brought)
#   npm run test:changed -- HEAD rig JSON (generated in web/assets/) --depth 1
set -u
cd "$(git rev-parse --show-toplevel)" || exit
files=$(uv run python -m source.affected --why "$@") || exit
sel=0
uv run python -m source.affected --c-units "$@" || sel=$?
case $sel in
  0) cu=' && jobdesk fw-test' ;;
  1) cu= ;;
  *) printf 'test:changed: G474 test selection failed (exit %s). Fix the selector error above before resubmitting.\n' "$sel" >&2
     exit 64 ;;
esac
# Quote each selected path as a single shell argument. A literal apostrophe closes and reopens the quoted word.
quoted=$(printf '%s\n' "$files" | sed "/^$/d; s/'/'\\\\''/g; s/^/'/; s/\$/'/") || exit 64
selected=$(printf '%s\n' "$quoted" | paste -sd ' ' -) || exit 64
command="jobdesk test $selected tests/*.test.mjs$cu && jobdesk assets-fresh && jobdesk tested"
# Nothing can be submitted from inside a task: the command is handed back.
[ -z "${JOBDESK_TASK:-}" ] || {
  printf 'test:changed: submit from your checkout:\n  %s\n' "$command" >&2
  exit 64
}
eval "$command"
