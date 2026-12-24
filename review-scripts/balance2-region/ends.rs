//! Random orders of what ends a cone, against the engine. Args: balance_stream.json first_seed seeds [secs].
//! Beside the engine runs a twin that is told, before every target, the cone the contract says stands. A cone that outlives its end, or is lost
//! without one, moves the two apart. One line of JSON per run.
use sp2_core::LEGS;
use sp2_core::engine::tube::{ball_dist, dist_to_segment};
use sp2_core::engine::{Abandon, ControlEngine, EngineCmd, StatusSnapshot, TickInput, TiltRegion};
use sp2_core::kin::rot::rpy_matrix;
use sp2_core::kin::{CrankIK, LegGeom};
use sp2_core::safety::accel::AccelGuard;
use sp2_core::wire::{BoardState, DriveState, QOK_ALL};
use std::collections::{BTreeMap, VecDeque};
type P = [f64; LEGS];
const DT: f64 = 1.0 / 800.0;
struct R(u64);
impl R {
    fn n(&mut self) -> u64 { self.0 = self.0.wrapping_add(0x9E3779B97F4A7C15); let mut z = self.0;
        z = (z ^ (z >> 30)).wrapping_mul(0xBF58476D1CE4E5B9); z = (z ^ (z >> 27)).wrapping_mul(0x94D049BB133111EB); z ^ (z >> 31) }
    fn u(&mut self) -> f64 { (self.n() >> 11) as f64 / (1u64 << 53) as f64 }
    fn r(&mut self, a: f64, b: f64) -> f64 { a + (b - a) * self.u() }
    fn i(&mut self, n: usize) -> usize { (self.u() * n as f64) as usize }
}
fn vec3(v: &serde_json::Value) -> [f64; 3] { std::array::from_fn(|i| v[i].as_f64().unwrap()) }
#[derive(Clone, Copy, PartialEq, Debug)]
struct Cone { home: [f64; 3], pivot: [f64; 3], cap: f64 }
impl Cone {
    fn region(&self) -> TiltRegion { TiltRegion::new(self.home, self.pivot, self.cap).unwrap() }
    fn at(&self, r: f64, p: f64) -> P {
        let (m, c) = (rpy_matrix(r, p, 0.0), self.pivot);
        let f = |i: usize| self.home[i] + c[i] - (m[3 * i] * c[0] + m[3 * i + 1] * c[1] + m[3 * i + 2] * c[2]);
        [f(0), f(1), f(2), r, p, 0.0]
    }
    fn off(&self, x: &P) -> f64 {
        let lean = (x[3].to_radians().cos() * x[4].to_radians().cos()).acos().to_degrees();
        let k = if lean > self.cap { self.cap / lean } else { 1.0 };
        ball_dist(x, &self.at(x[3] * k, x[4] * k))
    }
}
struct Side { e: ControlEngine, q: P, g: AccelGuard, read: f64, stride: f64, trips: u64, why: Vec<String>, refused: u32, hist: VecDeque<(f64, P)>, far: f64, out_ticks: u32, ex: u64, at: P }
impl Side {
    fn new(ik: CrankIK, at: &P) -> Self {
        let q = ik.solve(at, None, None).unwrap();
        Self { e: ControlEngine::new(ik, None, 800.0, 64), q, g: AccelGuard::new(), read: 0.0, stride: 0.0, trips: 0, why: vec![], refused: 0, hist: VecDeque::new(), far: 0.0, out_ticks: 0, ex: 0, at: *at }
    }
}
#[derive(Clone, Copy, PartialEq, Debug)]
enum K { Cone, Free }
fn main() {
    let a: Vec<String> = std::env::args().collect();
    let doc: serde_json::Value = serde_json::from_str(&std::fs::read_to_string(&a[1]).unwrap()).unwrap();
    let (s0, n): (u64, u64) = (a[2].parse().unwrap(), a[3].parse().unwrap());
    let secs: f64 = a.get(4).map_or(10.0, |s| s.parse().unwrap());
    let legs = std::array::from_fn(|i| { let g = &doc["legs"][i];
        LegGeom { upper: vec3(&g["upper"]), pivot: vec3(&g["pivot"]), e1: vec3(&g["e1"]), e2: vec3(&g["e2"]), w: vec3(&g["w"]), c: g["c"].as_f64().unwrap(), rod: g["rod"].as_f64().unwrap() } });
    let ik = CrankIK::new(vec3(&doc["center"]), legs);
    let (home, pivot, cap) = (vec3(&doc["home"]), vec3(&doc["pivot"]), doc["cap_deg"].as_f64().unwrap());
    // the cone of the ball in hand, of a ball 6 mm bigger, and of the same ball at a smaller cap
    let cones = [Cone { home, pivot, cap }, Cone { home, pivot: [pivot[0], pivot[1], pivot[2] + 6.0], cap: cap - 3.0 }, Cone { home, pivot, cap: cap * 0.5 }];
    for seed in s0..s0 + n { println!("{}", run(ik, &cones, seed, secs)); }
}
fn run(ik: CrankIK, cones: &[Cone; 3], seed: u64, secs: f64) -> serde_json::Value {
    let mut r = R(seed.wrapping_mul(7919) + 3);
    let level = cones[0].at(0.0, 0.0);
    let (mut a, mut b) = (Side::new(ik, &level), Side::new(ik, &level));
    let late = seed % 3; // HOST_WAY: every stream has its word, no read is lost in motion. 0 the grid, 1 a late tick now and then, 2 any spacing of the window
    let (mut t, mut seq) = (0.0f64, 0u16);
    let mut truth: Option<Cone> = None; // the cone the contract says stands
    let mut kind = K::Free; let mut cone = cones[0];
    let (mut fr, mut ph, mut amp) = ([0.0; 6], [0.0; 6], 0.0);
    let (mut start, mut from) = (0.0, level); let mut next = 0.02; let mut jump: Option<(f64, f64)> = None;
    let mut mute = 0.0; let mut off = 0.0f64; let mut streaming = false; let mut last = "boot"; let mut ev: BTreeMap<&str, u32> = BTreeMap::new();
    let mut by: BTreeMap<String, [u32; 4]> = BTreeMap::new(); let mut apart = 0.0f64; let mut apart_after = ""; let mut apart_t = f64::NAN; let mut board = BoardState::Off; let mut known = BoardState::Off;
    let host_way = std::env::var("HOST_WAY").is_ok();
    let trace = std::env::var("TRACE").is_ok(); let mut tr = (0u64, truth, kind, a.e.mode.kind());
    let mut k = 0u64; let mut gone: Option<(Cone, f64)> = None; let mut blind = false; let mut injected = 0u64;
    let mut stale_word = false; let wait_off = 0.0f64; let mut pending = false; let mut natural = false;
    while t < secs {
        let mut dt = match late { 0 => DT, 1 => if r.u() < 1.0 / 300.0 { [2.5e-3, 5e-3, 12e-3, 24.9e-3][r.i(4)] } else { DT }, _ => (r.r(0.63e-3f64.ln(), 5e-3f64.ln())).exp() };
        let (mut estop, mut nostat, mut badq, mut nant, mut nanl) = (false, false, false, false, false);
        let mut cmds: Vec<EngineCmd> = vec![]; let mut invalidate = false; let mut traj = false;
        k += 1;
        if off > 0.0 { board = BoardState::Off; off -= dt; } else if k > 2 && t >= wait_off { board = BoardState::On; }
        let mut said: Option<&str> = None;
        if t > 0.5 && board == BoardState::On && r.u() < 1.0 / 900.0 {
            let what = r.i(18);
            said = Some(match what {
                0 => { cmds.push(EngineCmd::Stop); "stop" }
                1 => { cmds.push(EngineCmd::Hold); "hold" }
                2 => { board = BoardState::Off; off = r.r(0.02, 0.4); "drives off" }
                3 => { estop = true; off = r.r(0.02, 0.4); "estop" }
                4 => { estop = true; board = BoardState::Off; off = r.r(0.02, 0.4); "estop with the board off" }
                5 => { nant = true; injected += 1; off = r.r(0.02, 0.4); "trip" }
                6 => { nostat = true; off = r.r(0.02, 0.4); "no status, then off" }
                7 => { nostat = true; "no status" }
                8 if !host_way => { badq = true; "a read missing" }
                9 => { invalidate = true; "link lost" }
                10 => { dt = r.r(0.25, 0.6); "host stall" }
                11 => { nanl = true; "link clock" }
                12 => { traj = true; "planned move" }
                13 | 14 => { mute = t + r.r(0.06, 3.0); "silence" }
                15 => { let c: P = std::array::from_fn(|_| r.r(-0.012, 0.012)); cmds.push(EngineCmd::SetCalZero(Some(c))); "calibration" }
                16 => { stale_word = true; "word alone" }
                _ => "new stream",
            });
        }
        t += dt;
        for s in [&mut a, &mut b] { s.e.observe_clock(if nanl { f64::NAN } else { t }); if invalidate { s.e.invalidate_motion(Abandon::LinkInterrupted); } }
        for c in &cmds { a.e.apply_cmd(*c); b.e.apply_cmd(*c); }
        if traj { for s in [&mut a, &mut b] { let stay = [s.e.setpoint; 8]; s.e.apply_cmd(EngineCmd::Hold); if s.e.traj.load(1, DT, &stay, &[[0.0; LEGS]; 8]) { s.e.apply_cmd(EngineCmd::StartTrajectory { start_t: t }); } } }
        let mut word = std::mem::take(&mut pending);
        if let Some(w) = said {
            last = w; *ev.entry(w).or_default() += 1;
            let ends = matches!(w, "stop" | "hold" | "drives off" | "estop" | "estop with the board off" | "trip" | "no status, then off" | "link lost" | "host stall" | "link clock" | "planned move");
            if ends { if let Some(c) = truth.take() { gone = Some((c, t)); } mute = t + off.max(0.0) + [0.0, 0.0, 0.02, 0.3][r.i(4)] + if off > 0.0 { 0.01 } else { 0.0 }; }
            // the host begins a new stream with its word; or (never the host's way) targets go on with none
            word |= w == "new stream" || w == "word alone" || (ends && (host_way || r.u() < 0.6));
            if ends || word { streaming = false; }
        }
        if std::mem::take(&mut natural) { pending = host_way || pending; if let Some(c) = truth.take() { gone = Some((c, t)); } streaming = false; }
        let can = board == BoardState::On && k > 6 && t >= mute && t >= next && !nanl; if word && !can && !stale_word { pending = true; word = false; }
        if !nanl && ((board == BoardState::On && k > 6 && t >= next && t >= mute) || (word && stale_word)) {
            if word || !streaming {
                if word || last == "boot" {
                    kind = if r.u() < 0.65 { K::Cone } else { K::Free };
                    cone = cones[if r.u() < 0.6 { 0 } else { r.i(3) }];
                    let w = (kind == K::Cone).then_some(cone);
                    if truth != w { if let Some(c) = truth { gone = Some((c, t)); } }
                    truth = w;
                    for s in [&mut a, &mut b] { s.e.apply_cmd(EngineCmd::StreamRegion(w.map(|c| c.region()))); }
                    if last == "boot" { last = "first"; }
                    if stale_word { stale_word = false; mute = t + r.r(0.0, 3.0); }
                }
                for i in 0..6 { fr[i] = r.r(0.3, 2.5); ph[i] = r.r(0.0, 6.0); } amp = r.r(2.0, 12.0);
                from = a.e.setpoint; start = f64::NAN; jump = (r.u() < 0.35).then_some((0.0, 0.0)); 
            }
            if t >= mute && board == BoardState::On {
                if start.is_nan() { start = t; from = a.e.setpoint; streaming = true; }
                next = (next + 0.0085).max(t);
                let x = t - start; if host_way { assert_eq!(truth, (kind == K::Cone).then_some(cone), "seed {seed} t {t}: a stream with no word"); }
                let mut to = if kind == K::Cone {
                    let (mut ro, mut pi) = if let Some(j) = &mut jump { if x > 0.9 && r.u() < 0.04 { let (g, l) = (r.r(0.0, 6.283), cone.cap * r.u().sqrt()); *j = (l * g.cos(), l * g.sin()); } *j }
                        else { (amp * ((fr[0] * x * 2.0 + ph[0]).sin() + 0.4 * (fr[1] * 5.0 * x).sin()), amp * ((fr[2] * x * 2.0 + ph[1]).sin() + 0.4 * (fr[3] * 5.0 * x).sin())) };
                    let h = ro.hypot(pi); let m = (cone.cap - 0.05).min(h) / h.max(1e-9); ro *= m; pi *= m; cone.at(ro, pi)
                } else {
                    std::array::from_fn(|i| level[i] + if i < 3 { 1.2 } else { 0.7 } * amp * ((fr[i] * x * 1.5 + ph[i]).sin() - ph[i].sin()) * 0.5)
                };
                // the way there from where the plate stands, 0.8 s (off the cone where it stood off it)
                { let u = (x / 0.8).min(1.0); let u = u * u * (3.0 - 2.0 * u); to = std::array::from_fn(|i| from[i] + (to[i] - from[i]) * u); }
                for (n, s) in [&mut a, &mut b].into_iter().enumerate() {
                    if n == 1 { s.e.apply_cmd(EngineCmd::StreamRegion(truth.map(|c| c.region()))); }
                    if s.hist.is_empty() { let p = s.e.setpoint; s.hist.push_back((t, p)); }
                    if s.e.apply_cmd(EngineCmd::SetPoseTarget { pose: to, expires_at: t + 0.05 }) { s.hist.push_back((t, to)); } else { s.refused += 1; }
                    while s.hist.len() > 420 { s.hist.pop_front(); }
                }
            }
        }
        if !nostat { known = board; }
        if blind { blind = false; }
        for (n, s) in [&mut a, &mut b].into_iter().enumerate() {
            let st = StatusSnapshot { seq, board_state: known, drives: [if known == BoardState::On { DriveState::On } else { DriveState::Off }; LEGS], clearable: true, now_s: t, off_s: 0.0, t_s: [t; LEGS], q_rad: s.q, qok: if badq { 0 } else { QOK_ALL }, tgt: seq, ack: seq, cfg: 1, fw: 1, back_mask: None };
            let o = s.e.step(TickInput { t: if nant { f64::NAN } else { t }, link_t: if nanl { f64::NAN } else { t }, link_up: true, status: (!nostat).then_some(st), emergency_stop: estop });
            if o.trips > s.trips { s.trips = o.trips; if !nant { s.why.push(format!("{t:.3} after {last}: {}", o.tripped.map_or(String::new(), |w| w.to_string()))); natural = true; if off <= 0.0 { off = 0.1; } } }
            if o.tube_exits > s.ex { by.entry(format!("{last}/{kind:?}")).or_default()[n + 2] += (o.tube_exits - s.ex) as u32; s.ex = o.tube_exits; }
            if dt >= 0.25 || invalidate || nanl { s.g = AccelGuard::new(); s.hist.clear(); }
            if let Some(q) = o.send_q {
                s.stride = q.iter().zip(&s.q).map(|(x, y)| (x - y).abs().to_degrees()).fold(s.stride, f64::max);
                if s.g.push(t, &q).is_err() { s.read = 1e9; }
                s.read = s.g.last_a.iter().flatten().fold(s.read, |m, v| m.max(*v)); s.q = q;
            } else { s.g = AccelGuard::new(); s.hist.clear(); }
            if o.mode_kind as u8 == 0 && s.hist.len() > 1 && !streaming && ball_dist(&s.at, &s.e.setpoint) < 1e-6 { let p = s.e.setpoint; s.hist.clear(); s.hist.push_back((t, p)); }
            s.at = s.e.setpoint;
            if o.send_q.is_some() && s.hist.len() > 1 {
                let x = s.e.setpoint; let h = s.hist.make_contiguous();
                let mut d = h.windows(2).map(|w| dist_to_segment(&x, &w[0].1, &w[1].1)).fold(f64::INFINITY, f64::min);
                if let Some(c) = truth { d = d.min(c.off(&x)); }
                if let Some((c, at)) = gone { if t - at < 1.0 { d = d.min(c.off(&x)); } }
                s.far = s.far.max(d); if trace && n == 0 && d > 1.5 && s.out_ticks % 25 == 0 { eprintln!("{t:.4} OUT by own reading {d:.2} hist {} truth {:?} gone {:?} direct region {:?}", s.hist.len(), truth.map(|c| c.cap), gone.map(|g| (g.0.cap, t - g.1)), o.tube_exits); } s.out_ticks += u32::from(d > 1.5); if d > 1.5 { by.entry(format!("{last}/{kind:?}")).or_default()[n] += 1; }
            }
        }
        if trace { if let Some(w) = said { eprintln!("{t:.4} EVENT {w}"); }
            if a.ex != tr.0 || truth != tr.1 || kind != tr.2 || a.e.mode.kind() != tr.3 { let z = truth.map(|c| (c.cap, c.pivot[2]));
                eprintln!("{t:.4} dt {:.2}ms jump {jump:.1?} from {from:.1?} last target {:.1?} exits {} (+{}) cone {:?} kind {kind:?} mode {:?} setpoint {:.3?} off its cone {:.2} age {:.3} far-now", dt * 1e3, a.hist.back().map(|h| h.1), a.ex, a.ex - tr.0, z, a.e.mode.kind(), a.e.setpoint, cone.off(&a.e.setpoint), a.hist.len());
                tr = (a.ex, truth, kind, a.e.mode.kind()); } }
        seq = seq.wrapping_add(1);
        let d = ball_dist(&a.e.setpoint, &b.e.setpoint);
        if d > 1e-5 && apart_after.is_empty() { apart_after = last; apart_t = t; }
        apart = apart.max(d);
    }
    let side = |s: &mut Side| { let o = s.e.step(TickInput { t: t + DT, link_t: t + DT, link_up: true, status: None, emergency_stop: false });
        serde_json::json!({"trips": s.trips - injected.min(s.trips), "why": s.why, "read": s.read, "stride": s.stride, "refused": s.refused, "exits": o.tube_exits, "short": o.crank_shortfalls, "unver": o.crank_unverified, "bout": o.crank_budget_out, "far": s.far, "outside": s.out_ticks, "overflow": o.tube_overflow}) };
    let (x, y) = (side(&mut a), side(&mut b));
    serde_json::json!({"seed": seed, "late": late, "ev": ev, "by": by, "apart": apart, "apart_after": apart_after, "apart_t": apart_t, "a": x, "b": y})
}
