#!/bin/sh
# sticky4.sh OUT: the path tests with sampled balls that hold hard (6.2 to 7.4 deg), four balls at a time
cd "$(dirname "$0")/../.."; O=$1
for s in 5 13 119 98 4 106 10 147; do echo $s; done | SP2_NO_JOBDESK=cloud xargs -P 4 -I{} sh -c 'uv run python -m evals.balltests F1 F2 F3 F4 F5 F6 --truth rand --seeds {} -j 1 > "'"$O"'/s{}.jsonl" 2>> "'"$O"'/err"'
cat "$O"/s*.jsonl > "$O/l.jsonl"; wc -l "$O/l.jsonl"
