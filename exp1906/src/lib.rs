//! The daemon's stream path (Tube with the region + PoseFilter::step_with + IK), one 800 Hz tick a call, for ctypes.
use sp2_core::LEGS;
use sp2_core::engine::{PoseFilter, TiltRegion, Tube, xp};
use sp2_core::kin::{CrankIK, LegGeom};
use sp2_core::safety::accel::guard_reading;
use sp2_core::tag_grid::filter_spacing_window;
use std::ffi::{CStr, c_char};
pub struct D { ik: CrankIK, f: PoseFilter, tube: Tube, x: [f64; LEGS], h: [Option<[f64; LEGS]>; 2], dtp: f64, rd: f64, rmax: f64 }
fn a3(v: &serde_json::Value) -> [f64; 3] { let a = v.as_array().unwrap(); std::array::from_fn(|i| a[i].as_f64().unwrap()) }
/// k: alin aang glin gang gyaw qdd rho1 omega noenv; NaN: the product's
#[unsafe(no_mangle)]
pub unsafe extern "C" fn dl_knobs(k: *const f64) {
    let k = unsafe { std::slice::from_raw_parts(k, 9) }; let mut b = xp::base(); let g = |i: usize, d: f64| if k[i].is_nan() { d } else { k[i] };
    b.alin = g(0, b.alin); b.aang = g(1, b.aang); b.glin = g(2, b.glin); b.gang = g(3, b.gang); b.gyaw = g(4, b.gyaw); b.qdd = g(5, b.qdd); b.rho1 = g(6, 0.0) > 0.0; b.omega = g(7, b.omega); b.noenv = g(8, 0.0) > 0.0;
    xp::set(b);
}
/// region: home xyz, pivot xyz, cap (null: none)
#[unsafe(no_mangle)]
pub unsafe extern "C" fn dl_new(geo: *const c_char, x0: *const f64, region: *const f64) -> *mut D {
    let geo: serde_json::Value = serde_json::from_str(&std::fs::read_to_string(unsafe { CStr::from_ptr(geo) }.to_str().unwrap()).unwrap()).unwrap();
    let l: Vec<LegGeom> = geo["legs"].as_array().unwrap().iter().map(|g| LegGeom { upper: a3(&g["upper"]), pivot: a3(&g["pivot"]), e1: a3(&g["e1"]), e2: a3(&g["e2"]), w: a3(&g["w"]), c: g["c"].as_f64().unwrap(), rod: g["rod"].as_f64().unwrap() }).collect();
    let ik = CrankIK::new(a3(&geo["center"]), [l[0], l[1], l[2], l[3], l[4], l[5]]);
    let x = unsafe { *(x0 as *const [f64; LEGS]) };
    let r = if region.is_null() { None } else { let r = unsafe { std::slice::from_raw_parts(region, 7) }; TiltRegion::new([r[0], r[1], r[2]], [r[3], r[4], r[5]], r[6]) };
    let (lo, hi) = filter_spacing_window(800.0);
    let mut f = PoseFilter::with_spacing_window(lo, hi); let mut tube = Tube::new(); tube.enter(&x, r); f.reset(tube.coords(&x));
    Box::into_raw(Box::new(D { ik, f, tube, x, h: [None, None], dtp: 0.0, rd: 0.0, rmax: 0.0 }))
}
/// out: pose 6, the guard's reading, steps the crank check cut, tube exits, tube overflows, steps that failed the check (none may), ticks an axis went past its target
#[unsafe(no_mangle)]
pub unsafe extern "C" fn dl_step(d: *mut D, target: *const f64, dt: f64, out: *mut f64) {
    let d = unsafe { &mut *d }; let tg = unsafe { *(target as *const [f64; LEGS]) }; let o = unsafe { std::slice::from_raw_parts_mut(out, 12) };
    let aim = d.tube.aim(&d.f, dt, &tg);
    let x = d.tube.with_map(&d.ik, |m| d.f.step_with(&aim, dt, m));
    d.x = d.tube.pose(&x); let xx = d.x; let _ = d.tube.observe(&xx);
    d.rd = 0.0;
    if let Some(q) = d.ik.cranks_deg(&d.x) {
        if let [Some(p), Some(b)] = d.h { let dq: [f64; LEGS] = std::array::from_fn(|i| q[i] - p[i]); let v: [f64; LEGS] = std::array::from_fn(|i| (p[i] - b[i]) / d.dtp); d.rd = guard_reading(&dq, dt, &v, d.dtp).iter().fold(0.0f64, |m, v| m.max(*v)); }
        d.h = [Some(q), d.h[0]];
    }
    d.dtp = dt; d.rmax = d.rmax.max(d.rd);
    o[..6].copy_from_slice(&d.x); o[6] = d.rd; o[7] = d.f.crank_limited() as f64; o[8] = d.tube.exits() as f64; o[9] = d.tube.overflow() as f64; o[10] = d.f.crank_shortfalls() as f64; o[11] = d.f.shortfalls() as f64;
}
#[unsafe(no_mangle)]
pub unsafe extern "C" fn dl_free(d: *mut D) { drop(unsafe { Box::from_raw(d) }); }
trait Deg { fn cranks_deg(&self, x: &[f64; LEGS]) -> Option<[f64; LEGS]>; }
impl Deg for CrankIK { fn cranks_deg(&self, x: &[f64; LEGS]) -> Option<[f64; LEGS]> { sp2_core::engine::crank_check::CrankMap::cranks(self, x).map(|q| q.map(f64::to_degrees)) } }
