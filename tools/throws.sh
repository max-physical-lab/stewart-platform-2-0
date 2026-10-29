#!/bin/sh
# sh tools/throws.sh <variant> <outdir> <n> <j> <seed> <spec|-> <vh:psi> …: Catch's throw rows (docs/catching-frontier.md §2), golf and ping-pong,
# h 100–2000 × r 0–120 × φ 0/30, n draws a point, the hidden level × 0.0577 (bring-up calibrated); vh:psi 0:0 is the drops. One frontier
# file per row under <outdir>. SP2_CEILING=t18m4h18 is its --ceiling (catching/ceiling.py: the tilt-cap screen; needs design/out/catching/ceiling/tilt18.json), SP2_SHARD=i/k is its --shard (every k-th trial from the i-th: a row split across jobs; the files merge in compare), SP2_H="100 300" its --h (default 100 300 1000 2000: a row's low drops only; the trials are the same draws), SP2_PLANNER=model|proc|tick (default tick) is frontier's --planner (run.sh forwards no environment: `env SP2_PLANNER=model sh tools/throws.sh …`). Meant for tools/run.sh (one compound command = one script):
#   sh tools/run.sh -m 1.4 -o design/out/catching/x 2 sh tools/throws.sh default design/out/catching/x 4 2 0 - 1000:180 500:90
variant=$1 out=$2 n=$3 j=$4 seed=$5 spec=$6
shift 6
for row in "$@"; do
  vh=${row%%:*} psi=${row##*:}
  set -- --ball golf pingpong --h ${SP2_H:-100 300 1000 2000} --r 0 40 80 120 --phi 0 30 -n "$n" --seed "$seed" --level-scale 0.0577 --variant "$variant" -j "$j" -o "$out"
  [ -z "${SP2_PLANNER:-}" ] || set -- "$@" --planner "$SP2_PLANNER"
  [ "$vh" = 0 ] || set -- "$@" --vh "$vh" --psi "$psi"
  [ "$spec" = - ] || set -- "$@" --spec "$spec"
  [ -z "${SP2_CEILING:-}" ] || set -- "$@" --ceiling "$SP2_CEILING"
  [ -z "${SP2_SHARD:-}" ] || set -- "$@" --shard "$SP2_SHARD"
  uv run python -m catching.frontier "$@" || exit $?
done
