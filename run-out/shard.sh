set -eu
runfile() {
    f=$1
    rc=0
    sh tools/test-one.sh "$f" > "$OUT/${f##*/}.log" 2>&1 || rc=$?
    echo "$rc $f" >> "$OUT/results"
    if [ "$rc" -ne 0 ]; then tail -40 "$OUT/${f##*/}.log"; fi
    return "$rc"
}
export -f runfile
printf '%s\n' tests/test_session_rec.py tests/test_tickwarm.py tests/test_balance_evals.py tests/test_ballgate.py tests/test_codemap_zones.py tests/test_jitcache_guard.py tests/test_real_no_sim_imports.py tests/test_relink_swap.py tests/test_write_path_guard.py | xargs -P 3 -n1 bash -c 'runfile "$1"' runner
cat "$OUT/results"
