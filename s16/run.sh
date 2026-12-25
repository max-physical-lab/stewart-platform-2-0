#!/bin/bash
# run.sh FAULT...: each fault against every test file that names its module, and the Stop tests; the same files clean first.
export SP2_NO_JOBDESK=1
[ -d .venv ] || uv sync -q
for n in "$@"; do
  f=$(sed -n 's|^+++ b/||p' "s16/$n.patch"); m=$(basename "$f" .py)
  tests=$(git grep -lwE "$m" -- 'tests/test_*.py'; ls tests/test_*stop*.py tests/test_idlepark*.py tests/test_park*.py)
  tests=$(echo "$tests" | sort -u | grep -v _e2e)
  echo "== $n clean: $(timeout 900 uv run pytest -q -p no:cacheprovider -n 4 $tests 2>&1 | grep -E '^(FAILED|ERROR)|passed|failed' | tail -4 | tr '\n' ' ')"
  git apply "s16/$n.patch" || { echo "== $n DOES NOT APPLY"; continue; }
  echo "== $n fault: $(timeout 900 uv run pytest -q -p no:cacheprovider -n 4 $tests 2>&1 | grep -E '^(FAILED|ERROR)|passed|failed' | cut -c1-200 | tail -5 | tr '\n' ' ')"
  git checkout -q -- "$f"
done
