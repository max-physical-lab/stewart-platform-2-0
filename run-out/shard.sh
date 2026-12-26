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
printf '%s\n' tests/test_rotation_alarm.py tests/test_report_next.py tests/test_balance_ending.py tests/test_ballenv.py tests/test_clearstamp.py tests/test_host_switch.py tests/test_readiness_push.py tests/test_relink_freeze.py tests/test_verbs_parity.py | xargs -P 3 -n1 bash -c 'runfile "$1"' runner
cat "$OUT/results"
