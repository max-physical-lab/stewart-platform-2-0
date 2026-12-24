# mut4.sh OUT I: the mutants of parts 4I..4I+3 of 24, each part in a copy of the checkout of its own
D=$(cd "$(dirname "$0")" && pwd); O=$1; PY=$PWD/.venv/bin/python; H=$PWD
[ -x "$PY" ] || PY=$(uv run python -c 'import sys; print(sys.executable)')
for j in 0 1 2 3; do
  W=$(mktemp -d); tar --exclude=./node_modules --exclude=./.venv --exclude=./.git --exclude=target -cf - . | tar -xf - -C $W
  (cd $W && PYTHONPATH=$W $PY -c 'import control.balancer as b; print(b.__file__)' > $O/m$j && PYTHONPATH=$W $PY $W/review-scripts/precise/mutants.py --part $(($2*4+j))/24 >> $O/m$j 2>&1; echo $? >> $O/rc) &
done; wait; cat $O/m?; ! grep -v '^0' $O/rc
