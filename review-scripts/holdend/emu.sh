export SP2_NO_JOBDESK='cloud session: no jobdesk'
batch() { for t in test_let_go test_ran_out; do seq 1 6 | xargs -P3 -I{} sh -c "uv run pytest -q -s -p no:cacheprovider tests/test_proof_holdend.py::$t > $OUT/$1-$t-{}.txt 2>&1; echo $1 $t {} rc=\$? \$(grep -hE '^E +Assertion|^RANOUT' $OUT/$1-$t-{}.txt | head -2 | cut -c1-260)"; done; }
batch new
git show origin/train-1228-holdend~2:host/served/idlepark.py > host/served/idlepark.py
git diff --stat
batch old
git checkout -q -- host
