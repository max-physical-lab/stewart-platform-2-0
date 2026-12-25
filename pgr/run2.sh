export PYTHONPATH=pgr:. OPENBLAS_NUM_THREADS=1
echo "=== new"; uv run python pgr/cut.py 2>&1 | grep -v warning; cp -R pgr/old/. .; echo "=== old (9dbb15a16)"; uv run python pgr/cut.py 2>&1 | grep -v warning
