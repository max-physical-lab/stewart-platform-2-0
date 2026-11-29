#!/bin/sh
# sh tools/ea-p1.sh: EA-P1, the exit gate of P1 in one command (docs/unify-plan 09 A4, 04 §4 items 3–4, §9 E3). Prints the table of
# rows (tools/ea_p1.py) and exits 0 only when every required row passes: the runbook three times in a row on each rig, the takeover
# within 6 s, and the crank-level loop's p99 ≤ 7.5 ms with overruns ≤ 1 %. The heavy part (scratch emu hubs, the runbook, 60 s of the
# loop) runs on felix through tools/run.sh (tools/ea_p1_run.py). The hubs are --machine emu: no serial port is opened, so the real
# machine's felixok check does not apply here.
set -u
here=$(cd "$(dirname "$0")/.." && pwd)
cd "$here" || exit 1
out=$(sh tools/run.sh 2 uv run python -m tools.ea_p1_run 2>&1)
rc=$?
printf '%s\n' "$out" | grep -v '^EA_P1_JSON ' | grep -v '^lane:\|^run:\|^felix-run:\|^\[sh' >&2
json=$(printf '%s\n' "$out" | grep '^EA_P1_JSON ' | tail -n 1 | sed 's/^EA_P1_JSON //')
[ -n "$json" ] || json='{"rows": []}'  # the run died before its rows: every required row is then "not run", a failure
[ "$rc" -eq 0 ] || echo "ea-p1: the felix run exited $rc (the rows it did produce are judged)" >&2
printf '%s' "$json" | uv run python -m tools.ea_p1
