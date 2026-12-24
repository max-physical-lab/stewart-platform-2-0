# sh review/cbm/lean.sh: the ruler of the cone made blind to the pitch (`lean_deg` with / for *): do the core's tests see it, and how far does the filter go by a ruler of its own (the search's)
set -u
export SP2_NO_JOBDESK='cloud session: no jobdesk'
R=rtcore/crates/sp2-core/src/engine/region.rs
sed -i 's|((roll \* DEG).cos() \* (pitch \* DEG).cos())|((roll * DEG).cos() / (pitch * DEG).cos())|' $R
git diff --stat -- $R; git diff -- $R | grep '^[-+] '
cargo test --locked --release --manifest-path rtcore/Cargo.toml -p sp2-core --no-fail-fast > "$OUT/lean-tests.txt" 2>&1; echo "tests rc $?"
grep -c '^test .* ok$' "$OUT/lean-tests.txt"; grep '^test .*FAILED' "$OUT/lean-tests.txt"
sh review/cbm/cbm.sh here hunt far 40 1
