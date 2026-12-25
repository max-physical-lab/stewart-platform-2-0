# time2.sh: the table and the kept files, then the tests as they were, one after the other in one process each
K="tests/test_real_stop_epoch.py tests/test_real_stop_modes.py tests/test_stop_admission_commit.py tests/test_stop_zero_consistency.py tests/test_stop_gaps_round7.py tests/test_stop_never_lost.py tests/test_stop_queue_start.py tests/test_stop_lock_order.py tests/test_stop_admission_latency.py"
G="tests/test_enable_admission_epoch.py tests/test_enable_after_stop.py tests/test_enable_barrier.py tests/test_platform_enable_command_path.py tests/test_platform_zero_stop.py tests/test_stop_install_window.py tests/test_stop_scenarios.py tests/test_zero_admission_writers.py tests/test_zero_commit_guard.py"
export SP2_NO_JOBDESK="cloud session: no jobdesk"
uv run python -m pytest -q -p no:cacheprovider $K tests/test_stop_rule.py | tail -1 | sed 's/^/== new /'
git apply mut/OLD.patch && uv run python -m pytest -q -p no:cacheprovider $K $G | tail -1 | sed 's/^/== old /'
git checkout -q -- tests; git clean -fdq tests
