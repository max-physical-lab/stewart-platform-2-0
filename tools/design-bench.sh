#!/bin/sh
# sh tools/design-bench.sh: the design study's JS (node design/study.mjs,
# threshold.mjs) against its Python port (python -m design.study, threshold)
# on the same designs: CPU seconds (user + sys, all processes: robust to a
# loaded host) and wall seconds of each, then design.coverage_parity on each
# pair and the two threshold tables. Meant for felix:
#   sh tools/felix-run.sh <ref> 'sh tools/design-bench.sh' design/out/bench
# -> design/out/bench/{times.txt, *.json, parity_*.json}
set -eu
out=design/out/bench
mkdir -p "$out"
: > "$out/times.txt"
t() { # label command…: one timed run, appended to times.txt
  label=$1; shift
  /usr/bin/time -p "$@" 2> "$out/time_$label.txt" > "$out/log_$label.txt" || echo "$label failed" >> "$out/times.txt"
  awk -v l="$label" '/^real/ {r=$2} /^user/ {u=$2} /^sys/ {s=$2} END {printf "%-12s wall %8.1f s  cpu %8.1f s\n", l, r, u + s}' \
    "$out/time_$label.txt" >> "$out/times.txt"
}
J="node design/study.mjs --full 0" P="uv run python -m design.study --full 0"
G="--r 110:130:10 --beta 9:12:3"        # 6 designs + the built plate, 32 rays, refine 3
B="--r 115,125 --beta 10 --dirs 200 --refine 6"  # 2 + 1 designs, 212 rays
W="--r 105:130:5 --beta 8:14:2"          # 24 + 1 designs
uv run python -c "import design.study, space.ik" # numba's cache and the venv warm, outside the clocks
t js_w1 $J $G --workers 1 --out bench/js_w1
t py_w1 $P $G --workers 1 --out bench/py_w1
t js_212 $J $B --workers 1 --out bench/js_212
t py_212 $P $B --workers 1 --out bench/py_212
t js_w5 $J $W --workers 5 --out bench/js_w5
t py_w5 $P $W --workers 5 --out bench/py_w5
for x in w1 212 w5; do
  uv run python -m design.coverage_parity "$out/js_$x.json" "$out/py_$x.json" --json "$out/parity_$x.json" \
    > "$out/parity_$x.txt" || true
done
# threshold: each side's own home scan, then its bisection to 0.5°
H="--r 110,120 --beta 6:12:1 --home-only 1 --workers 4"
t js_home node design/study.mjs $H --out bench/js_home
t py_home uv run python -m design.study $H --out bench/py_home
t js_thr node design/threshold.mjs bench/js_home.json --r 110,120 --workers 4 --out bench/js_thr
t py_thr uv run python -m design.threshold bench/py_home.json --r 110,120 --workers 4 --out bench/py_thr
cat "$out/times.txt" "$out"/parity_*.txt
