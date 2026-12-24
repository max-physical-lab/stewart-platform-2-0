//! ControlEngine as a filter on stdin/stdout. Args: balance_stream.json. First record in: home[3] pivot[3] cap start[6].
//! Per tick in (f64 LE): op, pose[6], dt. op bits: 1 target, 2 Stop, 4 Hold, 8 say the region, 16 unsay it.
//! Out: pose[6] sent[6] age exits shortfalls unverified budget_out spacing expiries mode trips read(the board's worst) stride overflow
use std::io::{Read, Write};
use sp2_core::LEGS;
use sp2_core::engine::{ControlEngine, EngineCmd, StatusSnapshot, TickInput, TiltRegion};
use sp2_core::kin::{CrankIK, LegGeom};
use sp2_core::safety::accel::AccelGuard;
use sp2_core::wire::{BoardState, DriveState, QOK_ALL};
const DT: f64 = 1.0 / 800.0;
fn vec3(v: &serde_json::Value) -> [f64; 3] { std::array::from_fn(|i| v[i].as_f64().unwrap()) }
fn status(seq: u16, state: BoardState, t: f64, q: [f64; LEGS]) -> StatusSnapshot {
    StatusSnapshot { seq, board_state: state, drives: [if state == BoardState::On { DriveState::On } else { DriveState::Off }; LEGS],
        clearable: true, now_s: t, off_s: 0.0, t_s: [t; LEGS], q_rad: q, qok: QOK_ALL, tgt: seq, ack: seq, cfg: 1, fw: 1, back_mask: None }
}
fn get<const N: usize>(r: &mut impl Read) -> Option<[f64; N]> {
    let mut out = [0.0; N];
    for x in &mut out { let mut b = [0u8; 8]; r.read_exact(&mut b).ok()?; *x = f64::from_le_bytes(b); }
    Some(out)
}
fn main() {
    let doc: serde_json::Value = serde_json::from_str(&std::fs::read_to_string(std::env::args().nth(1).unwrap()).unwrap()).unwrap();
    let legs = std::array::from_fn(|i| { let g = &doc["legs"][i];
        LegGeom { upper: vec3(&g["upper"]), pivot: vec3(&g["pivot"]), e1: vec3(&g["e1"]), e2: vec3(&g["e2"]), w: vec3(&g["w"]),
            c: g["c"].as_f64().unwrap(), rod: g["rod"].as_f64().unwrap() } });
    let ik = CrankIK::new(vec3(&doc["center"]), legs);
    let mut inp = std::io::BufReader::new(std::io::stdin().lock());
    let mut out = std::io::BufWriter::new(std::io::stdout().lock());
    let h: [f64; 13] = get(&mut inp).unwrap();
    let region = TiltRegion::new([h[0], h[1], h[2]], [h[3], h[4], h[5]], h[6]).unwrap();
    let start: [f64; 6] = std::array::from_fn(|i| h[7 + i]);
    let mut q = ik.solve(&start, None, None).unwrap();
    let mut eng = ControlEngine::new(ik, None, 800.0, 64);
    let (mut t, mut seq, mut guard) = (0.0, 0u16, AccelGuard::new());
    let mut refused = 0u32;
    let mut n = 0;
    loop {
        let boot = n < 4;
        let x: [f64; 8] = if boot { [0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, DT] } else { match get(&mut inp) { Some(x) => x, None => break } };
        let op = x[0] as u32;
        t += x[7];
        eng.observe_clock(t);
        if op & 2 != 0 { eng.apply_cmd(EngineCmd::Stop); }
        if op & 4 != 0 { eng.apply_cmd(EngineCmd::Hold); }
        if op & 8 != 0 { eng.apply_cmd(EngineCmd::StreamRegion(Some(region))); }
        if op & 16 != 0 { eng.apply_cmd(EngineCmd::StreamRegion(None)); }
        if op & 1 != 0 {
            let pose = std::array::from_fn(|i| x[i + 1]);
            if !eng.apply_cmd(EngineCmd::SetPoseTarget { pose, expires_at: t + 0.05 }) { refused += 1; }
        }
        let state = if n < 2 { BoardState::Off } else { BoardState::On };
        n += 1;
        let o = eng.step(TickInput { t, link_t: t, link_up: true, status: Some(status(seq, state, t, q)), emergency_stop: false });
        seq = seq.wrapping_add(1);
        let (mut read, mut stride, mut sent) = (0.0f64, 0.0f64, [f64::NAN; LEGS]);
        if let Some(s) = o.send_q {
            stride = s.iter().zip(&q).map(|(a, b)| (a - b).abs().to_degrees()).fold(0.0, f64::max);
            q = s; sent = s;
            if guard.push(t, &s).is_err() { read = 1e9; }
            read = guard.last_a.iter().flatten().fold(read, |m, a| m.max(*a));
        } else { guard = AccelGuard::new(); }
        if let Some(why) = o.tripped { eprintln!("t={t:.4} TRIP {why}"); }
        if boot { continue; }
        for v in eng.setpoint.iter().chain(&sent) { out.write_all(&v.to_le_bytes()).unwrap(); }
        let tail = [o.aim_age_s, o.tube_exits as f64, o.crank_shortfalls as f64, o.crank_unverified as f64, o.crank_budget_out as f64,
            o.spacing_violations as f64, o.stream_expiries as f64, f64::from(o.mode_kind as u8), o.trips as f64, read, stride, f64::from(refused)];
        for v in tail { out.write_all(&v.to_le_bytes()).unwrap(); }
        out.flush().unwrap();
    }
}
