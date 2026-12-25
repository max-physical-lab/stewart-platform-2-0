# sh h3r/run.sh LIST: the lines of h3r/LIST.txt (a case and its flags each), four at a time, one emulator and one state directory a line.
export SP2_NO_JOBDESK='cloud session: no jobdesk'
: "${OUT:=run-out}"
mkdir -p "$OUT"
export OUT
git rev-parse HEAD > "$OUT/sha.txt"
uv run --frozen python -c 'from tests.rtstub import sp2_daemon_binary; print(sp2_daemon_binary())' > "$OUT/build.txt" 2>&1
one() {
  n=$(printf %s "$1" | tr -c 'a-zA-Z0-9\n' '_' | cut -c1-90)
  d=$(mktemp -d)
  SP2_STATE_DIR="$d" SP2_CALIBRATION="$d/calibration.json" timeout "${LIMIT:-270}" uv run --frozen python -B h3r/cases.py $1 > "$OUT/$n.jsonl" 2> "$OUT/$n.err"
  echo "$1: rc $?" >> "$OUT/rc.txt"
  tail -c 6000 "$OUT/$n.err" > "$OUT/$n.err.t"; mv "$OUT/$n.err.t" "$OUT/$n.err"
}
if [ "$2" = one ]; then one "$3"; exit 0; fi
tr '\n' '\0' < "h3r/$1.txt" | xargs -0 -P4 -I{} sh h3r/run.sh "$1" one {}
grep -h '^#' "$OUT"/*.jsonl > "$OUT/summary.txt"
cat "$OUT/rc.txt" "$OUT/summary.txt"
