#!/bin/sh
# sh review-scripts/path/mutants.sh OUT: the mutants in four copies of the checkout at once, one core each; the copies' own files are what each runs.
out=$1; here=$PWD; pids=
for i in 0 1 2 3; do
  cp -a "$here" "/tmp/path-mutants-$i"
  (cd "/tmp/path-mutants-$i" && PYTHONPATH="$PWD" "$here/.venv/bin/python" review-scripts/path/mutants.py "--part=$i/4") > "$out/mutants.$i.txt" 2>&1 &
  pids="$pids $!"
done
rc=0
for p in $pids; do wait "$p" || rc=1; done
cat "$out"/mutants.?.txt
exit $rc
