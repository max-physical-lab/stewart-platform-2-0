# sh review/ct1/ct1.sh SRC ARGS...: the reader's probe on the core's sources of SRC (a sha, or `here`)
set -eu
export SP2_NO_JOBDESK='cloud session: no jobdesk'
src=$1; shift
if [ "$src" != here ]; then git fetch -q origin "$src" 2>/dev/null || true; rm -rf rtcore/crates/sp2-core/src; git checkout -q "$src" -- rtcore/crates/sp2-core/src; fi
E=rtcore/crates/sp2-core/src/engine
grep -q ct1_state $E/tick.rs || cat >> $E/tick.rs <<'R'

impl ControlEngine {
    #[doc(hidden)]
    pub fn ct1_state(&self) -> ([f64; 6], [f64; 6], bool, usize, bool) {
        let (direct, len, in_force) = self.tube.ct1_tube();
        (self.pose_filter.x, self.pose_filter.v, direct, len, in_force)
    }
}
R
grep -q ct1_tube $E/tube.rs || cat >> $E/tube.rs <<'R'

impl Tube {
    #[doc(hidden)]
    pub fn ct1_tube(&self) -> (bool, usize, bool) {
        (self.direct, self.len, self.in_force)
    }
}
R
cd review/ct1
[ -x "target/release/ct1-$src" ] || { cargo build --release > "$OUT/build-$src.txt" 2>&1 || { grep -A14 '^error' "$OUT/build-$src.txt" | head -150; exit 8; }; cp target/release/ct1 "target/release/ct1-$src"; }
exec "./target/release/ct1-$src" "$@"
