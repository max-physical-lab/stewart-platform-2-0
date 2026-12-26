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
printf '%s\n' tests/test_wiring_emu.py tests/test_real_emu.py tests/test_continuity_slowboot_emu.py tests/test_balance_reference.py tests/test_imports.py tests/test_kernwarm.py tests/test_real_start_runner.py tests/test_reprobe.py | xargs -P 3 -n1 bash -c 'runfile "$1"' runner
cat "$OUT/results"
