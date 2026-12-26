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
printf '%s\n' tests/test_emuworld.py tests/test_enable_proof_emu.py tests/test_command_age_emu.py tests/test_balance_feasible.py tests/test_host.py tests/test_job_stop_reports.py tests/test_real_path_characterization.py tests/test_replug.py tests/test_zero_writes_end_the_state.py | xargs -P 3 -n1 bash -c 'runfile "$1"' runner
cat "$OUT/results"
