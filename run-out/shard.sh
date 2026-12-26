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
printf '%s\n' tests/test_page_contract.py tests/test_real_enable_emu.py tests/test_balance_control.py tests/test_ball_push.py tests/test_camkernel.py tests/test_held_ball.py tests/test_pointplan.py tests/test_recovery_watch.py tests/test_tape.py | xargs -P 3 -n1 bash -c 'runfile "$1"' runner
cat "$OUT/results"
