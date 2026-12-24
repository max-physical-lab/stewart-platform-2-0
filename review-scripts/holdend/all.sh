export SP2_NO_JOBDESK='cloud session: no jobdesk'
grep -q 'pytest-timeout\|timeout' pyproject.toml || sed -i "s/\"--timeout=120\", //" review-scripts/holdend/mutants.py
uv run python review-scripts/holdend/mutants.py > $OUT/mutants.txt 2>&1; echo "mutants rc=$?"
K='wind_down or whichever_thread or never_seen_without or false_wait or lapsed'
seq 1 24 | xargs -P4 -I{} sh -c "uv run pytest -q -p no:cacheprovider -k '$K' tests/test_authrev.py > $OUT/real-{}.txt 2>&1; echo real-path {} rc=\$? \$(tail -1 $OUT/real-{}.txt)"
seq 1 18 | xargs -P6 -I{} sh -c "uv run pytest -q -s -p no:cacheprovider -k script_paused_by_a_page_that_left tests/test_idlepark.py > $OUT/home-{}.txt 2>&1; echo home {} rc=\$? \$(tail -1 $OUT/home-{}.txt)"
grep -h '^OUT ' $OUT/home-*.txt | cut -c1-400 | sort | uniq -c
