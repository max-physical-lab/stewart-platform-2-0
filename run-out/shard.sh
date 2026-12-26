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
printf '%s\n' tests/test_real_modes_emu.py tests/test_realpowerup_emu.py tests/test_plate_pose_emu.py tests/test_hold_finish_thread.py tests/test_emu_child_imports.py tests/test_modegate_reads.py tests/test_realpowerup.py tests/test_setpoint_kernel.py | xargs -P 3 -n1 bash -c 'runfile "$1"' runner
cat "$OUT/results"
