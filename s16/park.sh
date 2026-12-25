#!/bin/bash
export SP2_NO_JOBDESK=1
[ -d .venv ] || uv sync -q
git log --oneline -1; git status --short | head
for i in 1 2; do uv run pytest -q -p no:cacheprovider tests/test_real_move.py -k is_not_ended_by_it 2>&1 | tail -5; done
tests=$(git grep -lwE realpark -- 'tests/test_*.py'; ls tests/test_*stop*.py tests/test_idlepark*.py tests/test_park*.py)
uv run pytest -q -p no:cacheprovider -n 4 tests/test_real_move.py 2>&1 | grep -E "^E  |^(FAILED|ERROR)|passed|failed" | cut -c1-260 | head -40
uv run pytest -q -p no:cacheprovider -n 4 $(echo "$tests" | sort -u) 2>&1 | grep -E "^E  |^(FAILED|ERROR)|passed|failed" | cut -c1-260 | head -40
