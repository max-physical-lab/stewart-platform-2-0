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
printf '%s\n' tests/test_balance_ending_emu.py tests/test_zero_lock_hold.py tests/test_emu_hang.py tests/test_balance_sensing.py tests/test_jobdesk_rules.py tests/test_kfkernel.py tests/test_real_stop_epoch.py tests/test_rtclient_e2e.py | xargs -P 3 -n1 bash -c 'runfile "$1"' runner
cat "$OUT/results"
