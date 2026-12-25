# line.sh OUT FAMILY...: one core a family, BUDGET seconds each
O=$1; shift
printf '%s\n' "$@" | BUDGET=${BUDGET:-225} xargs -P4 -I{} uv run python -B bfr/probe.py "$O" {} 0 100000
