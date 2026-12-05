#!/bin/sh
# sh tools/pytest-run.sh <pytest args…>: pytest in a temp root of its own. pytest keeps the newest three pytest-N dirs under the user's
# shared temp root, so a run that starts while another runs deletes that run's basetemp, and its xdist workers fail in setup
# ("popen-gw0: no such file", #335). A passing run removes its root; a failing one keeps it and names it for the debugging.
bt=$(mktemp -d "${TMPDIR:-/tmp}/sp2-pytest.XXXXXX") || exit 1
PYTEST_DEBUG_TEMPROOT=$bt uv run pytest "$@"; r=$?
if [ $r -eq 0 ]; then rm -rf "$bt"; else echo "pytest-run: temp root kept (exit $r): $bt" >&2; fi
exit $r
