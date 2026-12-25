# the bounds under random disturbances, the let-go at every seed, the end of a run-up, the lean, the give-up; F12 of the ladder on this code
export PYTHONPATH=pgr:. OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
O=${OUT:-design/out/pgr}; mkdir -p "$O"
printf '%s\n' "bounds.py 100 130" "bounds.py 131 160" "seeds.py 0 6" "seeds.py 7 13" "seeds.py 14 19" "off.py" "giveup.py" "weak_push_passes.py" | xargs -P4 -I{} sh -c 'n=$(echo "{}" | tr -d " "); uv run python pgr/{} > "'$O'/$n.txt" 2>&1; echo "rc $?" >> "'$O'/$n.txt"'
