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
printf '%s\n' tests/test_waiting_report.py tests/test_session_freed_emu.py tests/test_envelope_contract.py tests/test_entrypoints.py tests/test_delivery_version.py tests/test_modectx.py tests/test_realmodes_plan.py tests/test_session_snapshot.py | xargs -P 3 -n1 bash -c 'runfile "$1"' runner
cat "$OUT/results"
