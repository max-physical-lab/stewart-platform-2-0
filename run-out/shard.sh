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
printf '%s\n' tests/test_affected.py tests/test_sim_stack_parity.py tests/test_balance_target.py tests/test_pathlimits.py tests/test_move_end_verdict.py tests/test_realsession_lifecycle.py tests/test_stop_rule.py | xargs -P 3 -n1 bash -c 'runfile "$1"' runner
cat "$OUT/results"
