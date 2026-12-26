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
printf '%s\n' tests/test_rtrun_host_died.py tests/test_gyro_alarm_emu.py tests/test_emu_marks_e2e.py tests/test_ballplay.py tests/test_command_age.py tests/test_machine_link_states.py tests/test_realframe_mode.py tests/test_run_save_peak.py | xargs -P 3 -n1 bash -c 'runfile "$1"' runner
cat "$OUT/results"
