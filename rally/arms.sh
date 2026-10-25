#!/bin/sh
# sh rally/arms.sh TAG [bench args …] -- ARM…: the rally's stress arms (docs/rally.md §4.7) on the drawn machine, one
# rally/bench.py run per arm (--over), each paired on the same seeds -> design/out/rally/bench_a_<arm><TAG>.json.
# Arms: base (as drawn), px2 (2 px), camd05 / camd1 (the camera turned σ 0.5° / 1° per axis), wa2 / wa5 (the wall's
# azimuth 2° / 5° off). Run it inside a lane:
#   sh tools/run.sh -m 1.4 3 -o design/out/rally sh rally/arms.sh _x -n 24 -j 3 --seed0 2000 --max-hits 100 -- px2 camd1
set -eu
tag=$1; shift
args=""
while [ $# -gt 0 ] && [ "$1" != "--" ]; do args="$args $1"; shift; done
[ $# -gt 0 ] && shift
for a in "$@"; do
  case $a in
    base) o="" ;; px2) o="--over px=2" ;; px15) o="--over px=1.5" ;;
    camd05) o="--over cam_deg=0.5" ;; camd1) o="--over cam_deg=1" ;;
    wa2) o="--over wall_deg=2" ;; wa5) o="--over wall_deg=5" ;;
    *) echo "unknown arm $a" >&2; exit 2 ;;
  esac
  # shellcheck disable=SC2086
  uv run python -m rally.bench $args $o --tag "_a_$a$tag"
done
