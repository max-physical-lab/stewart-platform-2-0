# sh zz_sweep.sh NAME SRC_SHA zz_run_cone|zz_run_takeover FROM COUNT_PER_CORE: four cores, seeds in order; the sources of SRC_SHA, or `here`
set -u
name=$1; src=$2; what=$3; from=$4; n=$5
T=rtcore/crates/sp2-core/tests/tube_region.rs
if [ "$src" != here ]; then
    git fetch -q origin "$src" 2>/dev/null
    git checkout -q "$src" -- rtcore/crates/sp2-core/src || exit 9
    grep -q "pub const V_G" rtcore/crates/sp2-core/src/tag_grid.rs || perl -0pi -e 's/A_G, V_G, filter_spacing_window\};/A_G, filter_spacing_window};\nconst V_G: f64 = 74.27;/; s/sp2_core::tag_grid::V_G/V_G/g' "$T"
    perl -0pi -e 's/    sp2_core::engine::crank_check::LIMITED.load\(std::sync::atomic::Ordering::Relaxed\)\n/    true\n/' "$T"
fi
sh tools/rust-test.sh --release -p sp2-core --test tube_region --no-run > "$OUT/$name-build.txt" 2>&1 || exit 8
for k in 0 1 2 3; do
    ZZ=$((from + k * n)),$n sh tools/rust-test.sh --release -p sp2-core --test tube_region "$what" -- --nocapture > "$OUT/$name-$k.txt" 2>&1 &
done
wait
