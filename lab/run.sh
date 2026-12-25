# sh lab/run.sh JOBS CASE...: the cases, JOBS at a time, one emulator each; each one's JSON line and log in $OUT
export SP2_NO_JOBDESK='cloud session: no jobdesk'
j=$1; shift
printf '%s\n' "$@" | xargs -P"$j" -I{} sh -c 'f=$(echo {} | tr : _); uv run --frozen python -B lab/sa.py {} "$OUT/$f.json" $SA >"$OUT/$f.log" 2>&1; echo "{} rc=$?"'
cat "$OUT"/*.json > "$OUT/all.jsonl"
