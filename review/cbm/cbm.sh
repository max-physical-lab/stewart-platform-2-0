# sh review/cbm/cbm.sh SRC BIN ARGS...: BIN of the probe on the core's sources of SRC (a sha, or `here`)
set -eu
export SP2_NO_JOBDESK='cloud session: no jobdesk'
src=$1 bin=$2; shift 2
if [ "$src" != here ]; then git fetch -q origin "$src" 2>/dev/null || true; rm -rf rtcore/crates/sp2-core/src; git checkout -q "$src" -- rtcore/crates/sp2-core/src; fi
E=rtcore/crates/sp2-core/src/engine
grep -q cbm_filter $E/tick.rs || cat >> $E/tick.rs <<'R'

impl ControlEngine {
    #[doc(hidden)]
    pub fn cbm_filter(&self) -> ([f64; 6], [f64; 6], bool) {
        (self.pose_filter.x, self.pose_filter.v, self.tube.cbm_direct())
    }
}
R
grep -q cbm_direct $E/tube.rs || cat >> $E/tube.rs <<'R'

impl Tube {
    #[doc(hidden)]
    pub fn cbm_direct(&self) -> bool {
        self.direct
    }
}
R
grep -q cbm_gains $E/region.rs || cat >> $E/region.rs <<'R'

impl TiltRegion {
    #[doc(hidden)]
    pub fn cbm_gains(&self, ik: &crate::kin::CrankIK) -> Option<Pose> {
        self.gains(ik)
    }
    #[doc(hidden)]
    pub fn cbm_nearest(&self, x: &Pose) -> Pose {
        self.nearest(x)
    }
}
R
cd review/cbm
cargo build --release --bins > "$OUT/build.txt" 2>&1 || { grep -A12 '^error' "$OUT/build.txt" | head -120; exit 8; }
exec "./target/release/$bin" "$@"
