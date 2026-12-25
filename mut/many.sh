# many.sh N W: the table N times with W workers on this machine (more of them than cores: threads wait for their turn)
export SP2_NO_JOBDESK="cloud session: no jobdesk"
i=0; while [ $i -lt $1 ]; do i=$((i+1)); uv run python -m pytest -q -p no:cacheprovider -n $2 --tb=short tests/test_stop_rule.py > /tmp/many.log 2>&1; tail -1 /tmp/many.log; grep -E "^E  |^FAILED" /tmp/many.log | head -20; done
