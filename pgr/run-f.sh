# F12 (pushes off a path), which the new limit of a push's speed also judges; then H1, H6 of the ladder on the code of before
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
O=${OUT:-design/out/pgr}; mkdir -p "$O"
printf '%s\n' "F12 0-4 tennis" "F12 5-9 tennis" "F12 0-4 rand" "F12 5-9 rand" | xargs -P4 -L1 sh -c 'uv run python -m evals.balltests $0 --seeds $1 --truth $2 > "'$O'/$0-$1-$2.jsonl" 2> "'$O'/$0-$1-$2.err"; echo "rc $?" >> "'$O'/$0-$1-$2.err"'
