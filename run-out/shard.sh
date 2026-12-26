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
printf '%s\n' tests/test_espota.py tests/test_config_ref_reboot_emu.py tests/test_wiring_motion_emu.py tests/test_balance_heard.py tests/test_balancer.py tests/test_camera_lost.py tests/test_gate_rows.py tests/test_move_save_window.py tests/test_realsession_safety.py tests/test_stop_rule.py | xargs -P 3 -n1 bash -c 'runfile "$1"' runner
cat "$OUT/results"
