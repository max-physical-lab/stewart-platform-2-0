# sh review/ct1/law.sh BRANCH SEEDS TESTS TRUTHS EVERY: the streams of the law of BRANCH, played by the old tube and the new
set -eu
export SP2_NO_JOBDESK='cloud session: no jobdesk'
here=$PWD
git fetch -q origin "$1"; git worktree add -q --detach /tmp/law FETCH_HEAD 2>/dev/null || git -C /tmp/law checkout -q FETCH_HEAD
( cd /tmp/law && uv run python "$here/review/ct1/streams.py" /tmp/streams.txt "$2" "$3" "$4" ) > "$OUT/streams.txt" 2>&1 || { tail -30 "$OUT/streams.txt"; exit 7; }
grep -c ok "$OUT/streams.txt" || true; head -40 "$OUT/streams.txt"
for src in ee845e625 9dbb15a16; do echo "== $src"; sh review/ct1/ct1.sh $src delay "$5" /tmp/streams.txt; done
