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
printf '%s\n' tests/test_stop_rests.py tests/test_real_camera_fault_emu.py tests/test_emufix.py tests/test_ballthrow.py tests/test_daemon_dropped.py tests/test_mode_frame.py tests/test_realmodes.py tests/test_session_calib_one_store.py | xargs -P 3 -n1 bash -c 'runfile "$1"' runner
cat "$OUT/results"
