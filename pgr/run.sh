#!/bin/sh
# run.sh: the probes, on the new code and on the code before it
export PYTHONPATH=pgr:. OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
O=${OUT:-design/out/pgr}; mkdir -p "$O"
uv run python pgr/held.py > "$O/held-new.txt" 2>&1 & 
uv run python pgr/bounds.py 0 40 > "$O/bounds-a.txt" 2>&1 &
uv run python pgr/bounds.py 41 80 > "$O/bounds-b.txt" 2>&1 &
wait
cp -R pgr/old/. .
uv run python pgr/held.py old > "$O/held-old.txt" 2>&1
for f in "$O"/*.txt; do echo "=== $f"; cat "$f"; done
