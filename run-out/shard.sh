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
printf '%s\n' tests/test_continuity_emu.py tests/test_emutime.py tests/test_zeros_frame_log.py tests/test_ball_ladder.py tests/test_pathlimits.py tests/test_loopmargin.py tests/test_realbuild_judge.py tests/test_rtrun_trip_doubt.py | xargs -P 3 -n1 bash -c 'runfile "$1"' runner
cat "$OUT/results"
