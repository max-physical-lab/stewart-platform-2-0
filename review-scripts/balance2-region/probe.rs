//! Two small questions to the engine, on a tilting plate in motion. Args: balance_stream.json.
//! 1. A new stream begins `gap` after a Hold, from where the plate stands, while the brake may still run: how far outside the tube does it go?
//! 2. One status without a valid read while the plate moves at a given speed: does the guard trip?
use sp2_core::LEGS;
use sp2_core::engine::{ControlEngine, EngineCmd, StatusSnapshot, TickInput, TiltRegion};
use sp2_core::kin::{CrankIK, LegGeom, rot::rpy_matrix};
use sp2_core::wire::{BoardState, DriveState, QOK_ALL};
type P = [f64; LEGS];
const DT: f64 = 1.0 / 800.0;
fn vec3(v: &serde_json::Value) -> [f64; 3] { std::array::from_fn(|i| v[i].as_f64().unwrap()) }
fn main() {
    let doc: serde_json::Value = serde_json::from_str(&std::fs::read_to_string(std::env::args().nth(1).unwrap()).unwrap()).unwrap();
    let legs = std::array::from_fn(|i| { let g = &doc["legs"][i];
        LegGeom { upper: vec3(&g["upper"]), pivot: vec3(&g["pivot"]), e1: vec3(&g["e1"]), e2: vec3(&g["e2"]), w: vec3(&g["w"]), c: g["c"].as_f64().unwrap(), rod: g["rod"].as_f64().unwrap() } });
    let ik = CrankIK::new(vec3(&doc["center"]), legs);
    let (home, c, cap) = (vec3(&doc["home"]), vec3(&doc["pivot"]), doc["cap_deg"].as_f64().unwrap());
    let cone = TiltRegion::new(home, c, cap).unwrap();
    let at = |r: f64, p: f64| -> P { let m = rpy_matrix(r, p, 0.0); let f = |i: usize| home[i] + c[i] - (m[3 * i] * c[0] + m[3 * i + 1] * c[1] + m[3 * i + 2] * c[2]); [f(0), f(1), f(2), r, p, 0.0] };
    let run = |first: bool, second: bool, gap: usize, w: f64, badq: bool| {
        let mut e = ControlEngine::new(ik, None, 800.0, 64); let mut q = ik.solve(&at(0.0, 0.0), None, None).unwrap();
        let (mut t, mut trip, mut top) = (0.0, String::new(), 0.0f64); let mut from = [0.0; LEGS]; let mut worst = 0.0f64; let mut ex0 = 0; let mut ex = 0;
        let cut = 1000usize; let mut was = 0.0;
        for k in 0..2600usize {
            t += DT; e.observe_clock(t);
            if k == 5 { e.apply_cmd(EngineCmd::StreamRegion(first.then_some(cone))); }
            if !badq && k == cut { e.apply_cmd(EngineCmd::Hold); ex0 = ex; }
            if !badq && k == cut + gap { from = e.setpoint; e.apply_cmd(EngineCmd::StreamRegion(second.then_some(cone))); }
            let x = k as f64 * DT;
            let to = if k < cut || badq { at(9.0 * (w * x).sin(), 5.0 * (w * x * 0.8).sin()) } else { let u = ((k - cut).saturating_sub(gap) as f64 * DT / 0.8).min(1.0); let u = u * u * (3.0 - 2.0 * u); let g = at(3.0, -2.0); std::array::from_fn(|i| from[i] + (g[i] - from[i]) * u) };
            if k > 5 && k % 7 == 0 && (badq || k < cut || k >= cut + gap) { e.apply_cmd(EngineCmd::SetPoseTarget { pose: to, expires_at: t + 0.05 }); }
            let state = if k < 2 { BoardState::Off } else { BoardState::On };
            let st = StatusSnapshot { seq: k as u16, board_state: state, drives: [DriveState::On; LEGS], clearable: true, now_s: t, off_s: 0.0, t_s: [t; LEGS], q_rad: q, qok: if badq && k == cut { 0 } else { QOK_ALL }, tgt: 0, ack: 0, cfg: 1, fw: 1, back_mask: None };
            let o = e.step(TickInput { t, link_t: t, link_up: true, status: Some(st), emergency_stop: false });
            if let Some(s) = o.send_q { let v = s.iter().zip(&q).map(|(a, b)| (a - b).abs().to_degrees() / DT).fold(0.0, f64::max); if k == cut - 1 { was = v; } top = top.max(v); q = s; }
            if let Some(x) = o.tripped { if trip.is_empty() { trip = x.to_string(); } }
            ex = o.tube_exits; if let Some(x) = o.tube_exit { worst = worst.max(x.dist); }
        }
        (ex - ex0, worst, trip, was)
    };
    println!("1. ticks outside after a Hold, then a new stream `gap` ticks later (moving 9 deg at w rad/s)");
    for (a, b) in [(false, true), (true, false), (true, true), (false, false)] { for w in [4.0, 8.0] {
        let r: Vec<String> = [0usize, 4, 16, 40, 80, 160, 400].iter().map(|g| { let r = run(a, b, *g, w, false); format!("{}:{}", (*g as f64 * 1.25) as u32, r.0) }).collect();
        println!("  cone before {a}, after {b}, w {w}: ms:ticks {}", r.join("  ")); } }
    println!("2. one status with no valid read while moving");
    for w in [0.3, 1.0, 2.0, 4.0, 8.0] { let r = run(true, true, 0, w, true); println!("  crank {:.1} deg/s before it: {}", r.3, if r.2.is_empty() { "no trip" } else { &r.2 }); }
}
