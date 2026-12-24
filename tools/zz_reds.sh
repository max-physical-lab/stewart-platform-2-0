# the reds of fix-budget's cloud runs, on the base c363112f4: do they come from the branch or from the machine
set -u
git checkout -q c363112f4 -- . || exit 9
git log -1 --format=%h c363112f4 > "$OUT/on.txt"; id -u >> "$OUT/on.txt"
for f in tests/test_felix_recover.py tests/test_delivery_version.py; do
    sh tools/test-one.sh "$f" > "$OUT/$(basename "$f").txt" 2>&1; echo "rc=$?" >> "$OUT/$(basename "$f").txt"
done
t=rawlog::a_raw_log_that_fails_to_write_tells_the_client_why_and_counts_what_it_drops
sh tools/rust-test.sh -p sp2-daemon --test daemon_e2e "$t" > "$OUT/rawlog-root.txt" 2>&1; echo "rc=$?" >> "$OUT/rawlog-root.txt"
bin=$(grep -oE 'target/debug/[^ )]*daemon_e2e-[0-9a-f]*' "$OUT/rawlog-root.txt" | head -1)
chmod -R a+rX . ; d=$PWD; while [ "$d" != / ]; do chmod a+x "$d"; d=$(dirname "$d"); done
(cd rtcore/crates/sp2-daemon && setpriv --reuid=65534 --regid=65534 --clear-groups env HOME=/tmp TMPDIR=/tmp "../../$bin" "$t") > "$OUT/rawlog-nobody.txt" 2>&1; echo "rc=$? bin=$bin" >> "$OUT/rawlog-nobody.txt"
