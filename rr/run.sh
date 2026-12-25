#!/bin/sh
# run.sh OUT POINT:N…: moves.py cases, four at a time, from the checkout under test; one line a case in OUT/lines.txt, its JSON beside it.
out=$1; shift; here=$(cd "$(dirname "$0")" && pwd); mkdir -p "$out"
export PYTHONPATH="$PWD" SP2_NO_JOBDESK='cloud session: no jobdesk'
printf '%s\n' "$@" | xargs -P${RR_P:-4} -I{} sh -c 'c={}; timeout "${RR_LIMIT:-280}" uv run --frozen python "$0/moves.py" "${c%%:*}" "${c##*:}" "$1" 2>"$1/$(echo $c | tr : -).err"' "$here" "$out" | tee "$out/lines.txt"
exit 0
