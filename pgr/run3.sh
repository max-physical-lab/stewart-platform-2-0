export PYTHONPATH=pgr:. OPENBLAS_NUM_THREADS=1
cp -R pgr/old/. .; uv run python pgr/off.py a-only
