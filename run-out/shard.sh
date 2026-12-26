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
printf '%s\n' tests/test_require_on_settle.py tests/test_realdiag_emu.py tests/test_balance_crank.py tests/test_ball_score.py tests/test_certify_watch.py tests/test_home_sends_end_with_the_state.py tests/test_power_dispatch.py tests/test_release_patience.py tests/test_verbs.py | xargs -P 3 -n1 bash -c 'runfile "$1"' runner
cat "$OUT/results"
