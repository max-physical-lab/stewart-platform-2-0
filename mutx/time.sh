W=$PWD; PY=$(uv run --no-sync python -c "import sys; print(sys.executable)")
K="tests/test_real_stop_epoch.py tests/test_real_stop_modes.py tests/test_stop_admission_commit.py tests/test_stop_zero_consistency.py tests/test_stop_gaps_round7.py tests/test_stop_never_lost.py tests/test_stop_queue_start.py tests/test_stop_lock_order.py tests/test_stop_admission_latency.py"
G="tests/test_enable_admission_epoch.py tests/test_enable_after_stop.py tests/test_enable_barrier.py tests/test_platform_enable_command_path.py tests/test_platform_zero_stop.py tests/test_stop_install_window.py tests/test_stop_scenarios.py tests/test_zero_admission_writers.py tests/test_zero_commit_guard.py"
for v in new old new old; do
  D=$(cd "$(mktemp -d)" && pwd -P)
  for e in *; do case $e in web|cad|docs|bench|firmware|rtcore|node_modules) ln -s "$W/$e" "$D/$e" ;; mutx) ;; *) cp -R "$e" "$D/$e" ;; esac; done
  T="$K tests/test_stop_rule.py"; [ $v = new ] || { (cd $D && patch -s -p1) < mutx/OLD.patch; T="$K $G"; }
  (cd $D && PYTHONDONTWRITEBYTECODE=1 SP2_NO_JOBDESK='mutx planted-fault proof on a throw-away copy' $PY -m pytest -q -p no:cacheprovider $T | tail -1 | sed "s/^/== $v /"); rm -rf $D
done
