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
printf '%s\n' tests/test_motor_supply_emu.py tests/test_follow_diag_record.py tests/test_apart.py tests/test_ball_legs.py tests/test_camera_replaced.py tests/test_heard.py tests/test_plate_pose_history.py tests/test_rec_handover.py tests/test_stub_conformance.py | xargs -P 3 -n1 bash -c 'runfile "$1"' runner
cat "$OUT/results"
