#!/bin/sh
# sticky.sh OUT: the path tests with sampled balls that hold hard (6.2 to 7.4 deg): five that then roll freely, as ball 5 does, and three that do not
cd "$(dirname "$0")/../.."
for s in 5 13 119 98 4 106 10 147; do SP2_NO_JOBDESK=cloud uv run python -m evals.balltests F1 F2 F3 F4 F5 F6 --truth rand --seeds $s -j 4 >> "$1/l.jsonl" 2>> "$1/err"; done
wc -l "$1/l.jsonl"
