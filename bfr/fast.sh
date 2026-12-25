# fast.sh OUT: four cores, each its own quarter of the pictures
printf "0\n1\n2\n3\n" | BUDGET=${BUDGET:-235} xargs -P4 -I{} uv run python -B bfr/fastball.py "$1" {} 4 ${2:-100000}
