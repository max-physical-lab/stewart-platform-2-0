# sh review/cbm/tip.sh SHA: the core's whole suite on SHA, then the four changes its last commit says its tests see
set -u
export SP2_NO_JOBDESK='cloud session: no jobdesk'
git fetch -q origin "$1"
git worktree add -q --detach /tmp/cbm-tip "$1" || exit 9
cd /tmp/cbm-tip || exit 9
E=rtcore/crates/sp2-core/src/engine
suite() { cargo test --locked --release --manifest-path rtcore/Cargo.toml -p sp2-core --no-fail-fast > "$OUT/tip-$1.txt" 2>&1; echo "== $1: rc $?, $(grep -c '^test .* ok$' "$OUT/tip-$1.txt") pass"; grep '^test .*FAILED' "$OUT/tip-$1.txt"; }
suite asis
try() { sed -i "$3" "$E/$2"; git diff --quiet && { echo "== $1: nothing changed"; return; }; git diff | grep '^[-+] '; suite "$1"; git checkout -q -- rtcore; }
try lean region.rs 's|((roll \* DEG).cos() \* (pitch \* DEG).cos())|((roll * DEG).cos() / (pitch * DEG).cos())|'
try aim09 tube.rs 's|pub const AIM_MM: f64 = E_MM / 2.0;|pub const AIM_MM: f64 = 0.6 * E_MM;|'
try aim15 tube.rs 's|pub const AIM_MM: f64 = E_MM / 2.0;|pub const AIM_MM: f64 = 0.999 * E_MM;|'
try curve2 region.rs 's|const CURVATURE: f64 = 1.03;|const CURVATURE: f64 = 1.02;|'
