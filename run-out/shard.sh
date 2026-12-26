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
printf '%s\n' tests/test_real_safety.py tests/test_sim_restart_enable_emu.py tests/test_real_fatal_exit.py tests/test_trial_finish.py tests/test_realbuild_notready.py tests/test_run_replaced.py | xargs -P 3 -n1 bash -c 'runfile "$1"' runner
cat "$OUT/results"
