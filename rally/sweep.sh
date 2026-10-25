#!/bin/sh
# sh rally/sweep.sh [-n N] [-j J] [--max-hits H] [arm …]: the wall rally's sensitivity sweep (rally/sensitivity.py),
# one rally/bench.py run per arm, sequentially, each paired on the same seeds; run it inside a lane:
#   sh tools/lane.sh -m 1.2 <J> sh rally/sweep.sh -n 8 -j <J> --max-hits 30 [nom lat40 …]
# Arms (tag: --fix): the nominal (all quantities at their nominal) and one quantity held off it.
set -eu
n=8 j=1 cap=30
while [ $# -gt 0 ]; do
  case $1 in
    -n) n=$2; shift 2 ;;
    -j) j=$2; shift 2 ;;
    --max-hits) cap=$2; shift 2 ;;
    *) break ;;
  esac
done
arms=${*:-"nom lat40 lat60 px10 px20 lv025 lv05 lv10 e095 e105 ew090 ew110 tau16"}
fix() {
  case $1 in
    nom) echo "level=0" ;;
    lat40) echo "latency=0.04" ;; lat60) echo "latency=0.06" ;; lat80) echo "latency=0.08" ;;
    px10) echo "px=1.0" ;; px20) echo "px=2.0" ;;
    lv025) echo "level=0.25" ;; lv05) echo "level=0.5" ;; lv10) echo "level=1.0" ;;
    e095) echo "e=0.95" ;; e105) echo "e=1.05" ;;
    ew090) echo "ew=0.9" ;; ew110) echo "ew=1.1" ;; ew080) echo "ew=0.8" ;;
    mu05) echo "mu=0.5" ;; mu15) echo "mu=1.5" ;; tau06) echo "tau=0.6" ;; tau16) echo "tau=1.6" ;;
    cd08) echo "cd=0.8" ;; cd12) echo "cd=1.2" ;; muw05) echo "muw=0.5" ;;
    wd5) echo "wall_mm=5" ;; wd10) echo "wall_mm=10" ;; wd25) echo "wall_mm=25" ;; wa2) echo "wall_deg=2" ;; wa5) echo "wall_deg=5" ;;
    zero03) echo "zero=0.3" ;; zero1) echo "zero=1.0" ;; z1) echo "z=1" ;; z3) echo "z=3" ;;
    cam1) echo "cam_mm=1" ;; cam3) echo "cam_mm=3" ;; camd05) echo "cam_deg=0.5" ;; camd1) echo "cam_deg=1" ;;
    j0_08) echo "j0=0.8" ;; j0_12) echo "j0=1.2" ;;
    *) echo "unknown arm $1" >&2; exit 2 ;;
  esac
}
for a in $arms; do
  f=$(fix "$a")
  uv run python -m rally.bench -n "$n" -j "$j" --max-hits "$cap" --fix "$f" --tag "_s_$a"
done
