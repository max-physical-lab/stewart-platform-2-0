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
printf '%s\n' tests/test_real_move.py tests/test_sim_enable_gate_emu.py tests/test_relabel_reach_emu.py tests/test_applied.py tests/test_balance_stamp.py tests/test_calcli_writes.py tests/test_emu_state_dir.py tests/test_move_end_verdict.py tests/test_realsensor.py tests/test_silence_hold_watchdog.py | xargs -P 3 -n1 bash -c 'runfile "$1"' runner
cat "$OUT/results"
