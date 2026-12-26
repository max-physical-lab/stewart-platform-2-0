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
printf '%s\n' tests/test_cal_sync.py tests/test_brake_emu.py tests/test_turn_recovery_emu.py tests/test_assets_pair.py tests/test_balance_start.py tests/test_camera_hold.py tests/test_envvars.py tests/test_move_jobs.py tests/test_realsession_lifecycle.py tests/test_spawn_main.py | xargs -P 3 -n1 bash -c 'runfile "$1"' runner
cat "$OUT/results"
