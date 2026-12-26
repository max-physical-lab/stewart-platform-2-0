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
printf '%s\n' tests/test_session_ready.py tests/test_supply_restore_dark_emu.py tests/test_balance_envelope.py tests/test_ballfilter.py tests/test_client_digest.py tests/test_hub_startup_heavy_imports.py tests/test_readiness_push_faults.py tests/test_relink_rtcore_gate.py tests/test_watch_session_swap.py | xargs -P 3 -n1 bash -c 'runfile "$1"' runner
cat "$OUT/results"
