export PYTHONPATH=pgr:. OPENBLAS_NUM_THREADS=1
printf '%s\n' '0 9' '10 19' | xargs -P2 -L1 uv run python pgr/seeds.py
