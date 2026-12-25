#!/bin/sh
# builds fuzz.c against the core of this checkout and runs it: sh read1/fuzz.sh signs|stopscan|gapscan|fuzz FROM TO (split over 4)
cd "$(dirname "$0")/../firmware/g474" && cc -std=c99 -D_DEFAULT_SOURCE -ffp-contract=off -O2 -Icore -I../common -Itest -Iinclude ../../read1/fuzz.c core/*.c -lm -o /tmp/r1fuzz || exit 3
if [ "$1" = fuzz ]; then n=$((($3 - $2 + 4) / 4)); for k in 0 1 2 3; do echo "fuzz $(($2 + k * n)) $(($2 + (k + 1) * n - 1))"; done | xargs -P4 -L1 /tmp/r1fuzz; else /tmp/r1fuzz "$@"; fi
