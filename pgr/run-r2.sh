export PYTHONPATH=pgr:. OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
O=${OUT:-design/out/pgr}; mkdir -p "$O"
[ "$1" = old ] && cp -R pgr/old/. .
printf '%s\n' hand hidden free friction900 friction1240 side ahead uneven | xargs -P4 -I{} sh -c "uv run python pgr/r2.py {} $1 > '$O/r2-$1-{}.txt' 2>&1"
cat "$O"/r2-*.txt
