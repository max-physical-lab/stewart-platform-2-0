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
printf '%s\n' tests/test_calgeom_gate.py tests/test_calstatus_applied.py tests/test_trip_doubt_daemon_emu.py tests/test_balance_target.py tests/test_one_implementation.py tests/test_livestate.py tests/test_realbuild_companions.py tests/test_rtrun_tape_ticks.py | xargs -P 3 -n1 bash -c 'runfile "$1"' runner
cat "$OUT/results"
