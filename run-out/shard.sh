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
printf '%s\n' tests/test_espota.py tests/test_brake_emu.py tests/test_relabel_reach_emu.py tests/test_applied.py tests/test_balance_start.py tests/test_camera_lost.py tests/test_emu_relabel.py tests/test_mode_frame.py tests/test_realmodes_plan.py tests/test_setpoint_kernel.py | xargs -P 3 -n1 bash -c 'runfile "$1"' runner
cat "$OUT/results"
