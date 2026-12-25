#!/bin/sh
# Safety reader 2's probe: the new engine, then the old one with the host's re-telling (what REAL ran) and without.
export SP2_NO_JOBDESK='cloud session: no jobdesk'
P="sh tools/rust-test.sh -p sp2-core --lib probe_ipcr2 -- --nocapture --test-threads=1"
$P > "$OUT/new.txt" 2>&1; a=$?
git checkout -q d313cb674 -- rtcore/crates/sp2-core/src/engine/trim.rs rtcore/crates/sp2-core/src/engine/tick/brake.rs || exit 9
RETELL=16 $P > "$OUT/old-told.txt" 2>&1; b=$?
tail -n 90 "$OUT/new.txt" "$OUT/old-told.txt" | grep -v Compiling
echo "$a $b"; [ "$a$b" = 00 ]
