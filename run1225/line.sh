#!/bin/sh
# sh run1225/line.sh PARALLEL BASEPORT TASK:SEED ...: the trials of one cloud machine
n=$1 p=$2; shift 2
for t in "$@"; do p=$((p + 1)); echo "${t%:*} ${t#*:} $p"; done | xargs -P"$n" -L1 sh -c 'sh run1225/trial.sh "$0" "$1" "$2" "$OUT"'
