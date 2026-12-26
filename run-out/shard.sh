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
printf '%s\n' tests/test_cal_sync.py tests/test_unknown_ball_emu.py tests/test_ball_ladder.py tests/test_paths.py tests/test_move_jobs.py tests/test_realsession_safety.py tests/test_stop_sends_trim_freeze.py | xargs -P 3 -n1 bash -c 'runfile "$1"' runner
cat "$OUT/results"
