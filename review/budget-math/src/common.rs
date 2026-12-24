// Adversarial streams through ControlEngine; the firmware's own fw_admit.c judges every frame. Shared by the binaries (include!).
use sp2_core::engine::modes::ControlMode;
use sp2_core::engine::tube::{Tube, ball_dist, dist_to_segment};
use sp2_core::engine::{ControlEngine, EngineCmd, StatusSnapshot, TickInput, TickOutput, TiltRegion};
use sp2_core::kin::rot::rpy_matrix;
use sp2_core::kin::{CrankIK, LegGeom, ZERO_POSE};
use sp2_core::safety::accel::AccelGuard;
use sp2_core::tag_grid::{A_G, V_G, filter_spacing_window};
use sp2_core::wire::{BoardState, DriveState, QOK_ALL, tag_time};
use std::collections::BTreeMap;
use std::f64::consts::TAU;
type P = [f64; 6];
const DT: f64 = 1.0 / 800.0;
unsafe extern "C" {
    fn judge_new() -> *mut std::ffi::c_void;
    fn judge_free(p: *mut std::ffi::c_void);
    fn judge_enable(p: *mut std::ffi::c_void, q: *const f64);
    fn judge_frame(p: *mut std::ffi::c_void, tag: f64, q: *const f32) -> i32;
    fn judge_slewed(p: *mut std::ffi::c_void) -> u32;
    fn judge_why(p: *mut std::ffi::c_void) -> *const std::ffi::c_char;
}
struct Judge(*mut std::ffi::c_void);
impl Judge {
    fn new(q: &P) -> Self { unsafe { let j = Self(judge_new()); judge_enable(j.0, q.as_ptr()); j } }
    fn enable(&self, q: &P) { unsafe { judge_enable(self.0, q.as_ptr()) } }
    fn frame(&self, tag: f64, q: &P) -> i32 { let f = q.map(|v| v as f32); unsafe { judge_frame(self.0, tag, f.as_ptr()) } }
    fn why(&self) -> String { unsafe { std::ffi::CStr::from_ptr(judge_why(self.0)).to_string_lossy().into() } }
}
impl Drop for Judge { fn drop(&mut self) { unsafe { judge_free(self.0) } } }

struct Rng(u64);
impl Rng {
    fn n(&mut self) -> f64 {
        self.0 = self.0.wrapping_add(0x9E37_79B9_7F4A_7C15);
        let mut z = self.0;
        z = (z ^ (z >> 30)).wrapping_mul(0xBF58_476D_1CE4_E5B9);
        z = (z ^ (z >> 27)).wrapping_mul(0x94D0_49BB_1331_11EB);
        ((z ^ (z >> 31)) >> 11) as f64 / (1u64 << 53) as f64
    }
    fn r(&mut self, a: f64, b: f64) -> f64 { a + (b - a) * self.n() }
    fn k(&mut self, n: usize) -> usize { (self.n() * n as f64) as usize }
}
fn vec3(v: &serde_json::Value) -> [f64; 3] { std::array::from_fn(|i| v[i].as_f64().unwrap()) }
#[derive(Clone, Copy)]
struct Rig { ik: CrankIK, home: [f64; 3], pivot: [f64; 3], cap: f64 }
fn rig() -> (Rig, serde_json::Value) {
    let doc: serde_json::Value = serde_json::from_str(include_str!(concat!(env!("CARGO_MANIFEST_DIR"), "/../../rtcore/testdata/balance_stream.json"))).unwrap();
    let legs = std::array::from_fn(|i| { let g = &doc["legs"][i]; LegGeom {
        upper: vec3(&g["upper"]), pivot: vec3(&g["pivot"]), e1: vec3(&g["e1"]), e2: vec3(&g["e2"]), w: vec3(&g["w"]),
        c: g["c"].as_f64().unwrap(), rod: g["rod"].as_f64().unwrap() } });
    (Rig { ik: CrankIK::new(vec3(&doc["center"]), legs), home: vec3(&doc["home"]), pivot: vec3(&doc["pivot"]), cap: doc["cap_deg"].as_f64().unwrap() }, doc)
}
impl Rig {
    fn tilted(&self, roll: f64, pitch: f64) -> P {
        let (r, c) = (rpy_matrix(roll, pitch, 0.0), self.pivot);
        let at = |i: usize| self.home[i] + c[i] - (r[3 * i] * c[0] + r[3 * i + 1] * c[1] + r[3 * i + 2] * c[2]);
        [at(0), at(1), at(2), roll, pitch, 0.0]
    }
    fn region(&self) -> TiltRegion { TiltRegion::new(self.home, self.pivot, self.cap).unwrap() }
}
fn status(seq: u16, state: BoardState, t: f64, q: P) -> StatusSnapshot {
    StatusSnapshot { seq, board_state: state, drives: [if state == BoardState::On { DriveState::On } else { DriveState::Off }; 6],
        clearable: true, now_s: t, off_s: 0.0, t_s: [t; 6], q_rad: q, qok: QOK_ALL, tgt: seq, ack: seq, cfg: 1, fw: 1, back_mask: None }
}
/// tick spacings: the kind is drawn per stream
struct Gaps { kind: usize, k: usize, a: f64, b: f64, every: usize }
const KINDS: usize = 9;
impl Gaps {
    fn new(r: &mut Rng) -> Self { Self { kind: r.k(KINDS), k: 0, a: r.r(6.3e-4, 5e-3), b: r.r(5e-3, 25e-3), every: 2 + r.k(200) } }
    /// `fast`: the plate is at its fastest (an adversary's cue)
    fn next(&mut self, r: &mut Rng, fast: bool) -> f64 {
        let (lo, hi) = filter_spacing_window(800.0);
        self.k += 1;
        match self.kind {
            0 => DT,
            1 => lo,
            2 => if self.k % self.every == 0 { hi } else { DT },
            3 => if self.k % 2 == 0 { lo } else { hi },
            4 => lo * (hi / lo).powf(r.n()),
            5 => if self.k % self.every == 0 { self.b } else { self.a },
            6 => if fast { hi } else { lo },
            7 => if fast { lo } else { hi },
            _ => { if self.k % self.every == 0 { self.a = lo * (hi / lo).powf(r.n()); } if r.n() < 0.1 { self.b } else { self.a } }
        }.clamp(lo, hi)
    }
}
#[derive(Default, Clone)]
struct End { peak: f64, peak_nt: f64, stride: f64, what: String, trip: Option<String>, lost: Option<String>, far: f64, short: u64, unver: u64, budget: u64, exits: u64, viol: u64, ticks: u64, mode: String, stood: bool, farat: String, nonhold: u64, vmax: f64, off: f64, offat: String }
struct Bench { rig: Rig, eng: ControlEngine, t: f64, seq: u16, q: P, j: Judge, jl: Judge, lossy: f64, g: AccelGuard, e: End, prev_sent: Option<P>, out: Option<TickOutput>, trim: bool, tube: Tube, fake: bool, us: Vec<f32> }
impl Bench {
    fn at(rig: Rig, pose: &P) -> Self {
        let q = rig.ik.solve(pose, None, None).unwrap();
        let mut tube = Tube::new(); tube.enter(&ZERO_POSE, Some(rig.region()));
        let mut b = Self { rig, eng: ControlEngine::new(rig.ik, None, 800.0, 64), t: 100.0, seq: 0, q, j: Judge::new(&q), jl: Judge::new(&q), lossy: 0.0, g: AccelGuard::new(),
            e: End::default(), prev_sent: None, out: None, trim: false, tube, fake: false, us: vec![] };
        let mut r = Rng(1);
        for s in [BoardState::Off, BoardState::Off, BoardState::On, BoardState::On] { b.tick(DT, s, &mut r); }
        b
    }
    fn dead(&self) -> bool { self.e.trip.is_some() }
    fn tick(&mut self, dt: f64, state: BoardState, r: &mut Rng) {
        let was = self.eng.setpoint;
        self.t = tag_time(self.t + dt);
        let began = std::time::Instant::now(); let out = self.eng.step(TickInput { t: self.t, link_t: self.t, link_up: true, status: Some(status(self.seq, state, self.t, self.q)), emergency_stop: false }); self.us.push(began.elapsed().as_secs_f32() * 1e6);
        self.seq = self.seq.wrapping_add(1);
        self.e.ticks += 1;
        if let Some(t) = out.tripped && self.e.trip.is_none() { self.e.trip = Some(format!("engine: {t}")); }
        if let Some(sent) = out.send_q {
            if let Some(p) = self.prev_sent {
                let s = sent.iter().zip(&p).map(|(a, b)| (a - b).abs().to_degrees()).fold(0.0, f64::max);
                self.e.stride = self.e.stride.max(s);
                self.e.vmax = self.e.vmax.max(s / dt);
            }
            self.prev_sent = Some(sent);
            let f = sent.map(|v| f64::from(v as f32));
            let _ = self.g.push(self.t, &f);
            if let Some(a) = self.g.last_a { let m = a.iter().fold(0.0, |m: f64, v| m.max(*v)); if m > self.e.peak { self.e.peak = m; self.e.mode = format!("{:?}", self.eng.mode).chars().take(12).collect::<String>() + &format!(" t={:.4} dt={dt:.6}", self.t - 100.0); } }
            if self.j.frame(self.t, &sent) == 2 && self.e.trip.is_none() { self.e.trip = Some(format!("board: {}", self.j.why())); }
            // a repeat of a frame, and a link that loses some: a second board
            if r.n() < 0.02 { let _ = self.j.frame(self.t, &sent); }
            if r.n() >= self.lossy && self.jl.frame(self.t, &sent) == 2 && self.e.lost.is_none() { self.e.lost = Some(self.jl.why()); }
            self.q = sent;
        } else { self.prev_sent = None; self.g.reset(); }
        let c = self.tube.coords(&self.eng.setpoint);
        let d = self.rig.region().dist(&c); if d > self.e.far { self.e.far = d; self.e.farat = format!("t {:.4} {:.8}", self.t - 100.0, format!("{:?}", self.eng.mode)); }
        if ball_dist(&was, &self.eng.setpoint) > 1e-3 { self.e.nonhold += 1; } else if self.e.ticks > 6 { self.e.stood = true; }
        (self.e.short, self.e.unver, self.e.budget, self.e.exits, self.e.viol) = (out.crank_shortfalls, out.crank_unverified, out.crank_budget_out, out.tube_exits, out.spacing_violations);
        self.out = Some(out);
    }
    fn send(&mut self, p: P) -> bool { self.eng.apply_cmd(EngineCmd::SetPoseTarget { pose: p, expires_at: self.t + 0.1 }) }
    fn say(&mut self, r: Option<TiltRegion>) { self.eng.apply_cmd(EngineCmd::StreamRegion(r)); }
}
/// The adversary's target in the cone.
struct Cone { kind: usize, hold: f64, next: f64, tgt: (f64, f64), w: f64, dir: f64, was: P, vpk: f64, amp: f64, edge: bool }
impl Cone {
    fn new(r: &mut Rng) -> Self { Self { kind: r.k(7), hold: 0.008 * 40f64.powf(r.n()), next: 0.0, tgt: (0.0, 0.0), w: r.r(0.3, 12.0), dir: r.n() * TAU, was: ZERO_POSE, vpk: 0.0, amp: r.r(2.0, 21.19), edge: r.n() < 0.6 } }
    fn at(&mut self, t: f64, x: &P, dt: f64, r: &mut Rng, cap: f64) -> (P2, bool) {
        let v = ((x[3] - self.was[3]) / dt, (x[4] - self.was[4]) / dt);
        self.was = *x;
        let s = v.0.hypot(v.1);
        let slowing = s < 0.98 * self.vpk; let fast = s > 25.0 && !slowing;
        self.vpk = self.vpk.max(s);
        let polar = |l: f64, a: f64| (l * a.cos(), l * a.sin());
        match self.kind {
            // jumps
            0 | 1 => if t >= self.next { self.next = t + self.hold * if self.kind == 1 { r.r(0.3, 2.0) } else { 1.0 };
                self.tgt = polar(cap * if self.edge { 1.0 } else { r.n().sqrt() }, r.n() * TAU); },
            // the moment it slows: back where it came from, or across
            2 | 3 => if slowing && s > 1.0 || t > self.next { self.next = t + 0.3; self.vpk = 0.0;
                let back = v.1.atan2(v.0) + if self.kind == 2 { TAU / 2.0 } else { TAU / 4.0 * if r.n() < 0.5 { 1.0 } else { -1.0 } };
                self.tgt = polar(cap, if s > 1.0 { back } else { r.n() * TAU }); },
            // a sine along one direction, a circle, two sines
            4 => { let l = self.amp * (self.w * t).sin(); self.tgt = polar(l, self.dir); }
            5 => self.tgt = polar(self.amp, self.dir + self.w * t),
            // one axis stops as the other starts, axis-aligned steps
            _ => if t >= self.next { self.next = t + self.hold; let l = r.r(-1.0, 1.0) * cap * 0.7; if r.n() < 0.5 { self.tgt.0 = l } else { self.tgt.1 = l } }
        }
        // inside the cap, to its very edge
        let lean = (self.tgt.0.to_radians().cos() * self.tgt.1.to_radians().cos()).acos().to_degrees();
        if lean > cap { let k = cap / lean * (1.0 - 1e-12); self.tgt = (self.tgt.0 * k, self.tgt.1 * k); }
        (self.tgt, fast)
    }
}
type P2 = (f64, f64);
fn run(fam: &str, seed: u64, rig: Rig, trace: bool) -> End {
    let mut r = Rng(seed.wrapping_mul(0xD134_2543_DE82_EF95) ^ 77);
    let mut gaps = Gaps::new(&mut r);
    if let Ok(k) = std::env::var("KIND") { gaps.kind = k.parse().unwrap(); }
    let mut cone = Cone::new(&mut r); if let Ok(k) = std::env::var("CK") { cone.kind = k.parse().unwrap(); }
    let start = if r.n() < 0.5 { rig.tilted(0.0, 0.0) } else { let (l, a) = (rig.cap * r.n(), r.n() * TAU); rig.tilted(l * a.cos(), l * a.sin()) };
    let start = if start[3].hypot(start[4]) > 20.9 { rig.tilted(0.0, 0.0) } else { start };
    // a balance that starts at rest with its nudge on and finds the ball `found` s into it: from there the law, or an adversary that jumps in the cone
    let ball = fam.starts_with("ball");
    let start = if ball { rig.tilted(0.0, 0.0) } else { start };
    let found = if ball { r.r(0.0, 1.0) } else { 0.0 };
    let mut told: Vec<P> = vec![start];
    let mut b = Bench::at(rig, &start);
    b.lossy = if r.n() < 0.5 { 0.05 } else { 0.4 };
    let other = Rig { home: [r.r(-6.0, 6.0), r.r(-6.0, 6.0), 32.5 + r.r(-3.0, 8.0)], pivot: [0.0, 0.0, 94.925 + r.r(-15.0, 15.0)], cap: r.r(8.0, 16.0), ..rig };
    let dur = 2.5;
    let mut now_rig = rig;
    let (mut free, mut free_until) = (false, 0.0);
    let ph: P = std::array::from_fn(|_| r.n()); let fr: P = std::array::from_fn(|_| r.r(0.3, 1.8));
    let jumpy = r.n() < 0.6; let fh = r.r(0.02, 0.2); let room = r.r(0.3, 1.0);
    let (mut fk, mut fj): (f64, P) = (-1.0, [0.0; 6]);
    let mut last_ok = start; let mut mute = 0.0; let mut sent_k = -1.0; let mut fast = false; let mut fault = 0usize;
    let mut next_ev = r.r(0.05, 0.6);
    b.say(if fam == "bare" { None } else { Some(rig.region()) });
    b.e.what = format!("seed {seed} gaps {} cone {} hold {:.3} w {:.1}", gaps.kind, cone.kind, cone.hold, cone.w);
    let t0 = b.t;
    if fam == "trim" { b.trim = true; }
    let (mut law_x, mut law_v, mut law_a, mut law_next) = ((start[3], start[4]), (0.0f64, 0.0f64), (0.0, 0.0), 0.0);
    let mut dt = DT;
    while b.t - t0 < dur && !b.dead() {
        let t = b.t - t0;
        // events
        if t >= next_ev {
            next_ev = t + r.r(0.02, 0.5);
            match fam {
                "ends" | "all" => match r.k(8) {
                    0 => mute = t + r.r(0.09, 0.4),
                    1 => { b.eng.apply_cmd(EngineCmd::Stop); mute = t + if r.n() < 0.5 { 0.0 } else { r.r(0.0, 0.3) }; }
                    2 => { b.eng.apply_cmd(EngineCmd::Hold); b.say(Some(now_rig.region())); }
                    3 => b.say(None),
                    4 => { now_rig = if r.n() < 0.5 { other } else { rig }; b.say(Some(now_rig.region())); }
                    5 => { free = true; free_until = t + r.r(0.05, 0.8); if r.n() < 0.5 { b.say(None); } }
                    6 if fam == "all" => { let c = r.r(0.0, 0.03); b.eng.apply_cmd(EngineCmd::SetCalZero(Some(std::array::from_fn(|_| if r.n() < 0.5 { c } else { -c })))); }
                    7 if fam == "all" => fault = 1 + r.k(60),
                    _ => b.say(Some(now_rig.region())),
                },
                "take" => { if !free { b.e.stood = false; b.say(None); free = true; free_until = 9.0; } }
                "nudge" => { free = !free; free_until = t + 0.4; }
                "trim" | "late" if b.trim => { let c = r.r(0.0, 0.03); let q = b.eng.trim.cur.unwrap_or([0.0; 6]); let k = r.k(6);
                    let sgn = if q[k] > 0.0 { -1.0 } else { 1.0 }; b.eng.apply_cmd(EngineCmd::SetCalZero(Some([sgn * c; 6]))); next_ev = t + r.r(0.02, 0.3); }
                _ => {}
            }
        }
        if free && t > free_until { free = false; }
        // the host's target, at its own 120 Hz (or on every tick for some streams)
        if (t * 120.0).floor() > sent_k && t >= mute {
            sent_k = (t * 120.0).floor();
            let x = b.eng.setpoint;
            let p = if free || fam == "bare" {
                if (t / fh).floor() > fk { fk = (t / fh).floor(); fj = std::array::from_fn(|_| r.r(-1.0, 1.0)); }
                let lv = now_rig.tilted(0.0, 0.0); let rm = [25.0, 25.0, 12.0, 9.0, 9.0, 9.0];
                let p: P = std::array::from_fn(|i| lv[i] + room * rm[i] * if jumpy { fj[i] } else { (TAU * (fr[i] * t + ph[i])).sin() });
                if rig.ik.solve(&p, None, None).is_ok() { last_ok = p; } last_ok
            } else if ball && t < found { rig.tilted(0.0, 0.0) } else if fam == "law" || fam == "balllaw" || fam == "ballfast" { let quick = fam == "ballfast"; let push = if quick { 4500.0 } else { 1500.0 }; if t >= law_next { law_next = t + r.r(0.02, 0.25); let a = r.n() * TAU; law_a = (push * a.cos(), push * a.sin()); if r.n() < 0.3 { law_a = (0.0, 0.0); } } let h = 1.0 / 120.0; law_v.0 += law_a.0 * h; law_v.1 += law_a.1 * h; let n = law_v.0.hypot(law_v.1); let top = if quick { 72.2 - 23.2 * law_x.0.hypot(law_x.1) / rig.cap } else { 52.0 }; if n > top { law_v.0 *= top / n; law_v.1 *= top / n; } law_x.0 += law_v.0 * h; law_x.1 += law_v.1 * h; let l = (law_x.0.to_radians().cos() * law_x.1.to_radians().cos()).acos().to_degrees(); if l > rig.cap { let k = rig.cap / l * (1.0 - 1e-9); law_x = (law_x.0 * k, law_x.1 * k); } rig.tilted(law_x.0, law_x.1) } else { let (tg, f) = cone.at(t, &x, dt.max(1.0 / 120.0), &mut r, now_rig.cap); fast = f; now_rig.tilted(tg.0, tg.1) };
            let mut p = p;
            if ball && t < 1.0 { p[0] += 6.0 * 64.0 * (t * (1.0 - t)).powi(3); }
            told.push(p);
            if trace { let c = b.tube.coords(&p); println!("target {:.5} off the cone {:.4} mm; plate {:.4} mm", b.t - t0, b.rig.region().dist(&c), b.rig.region().dist(&b.tube.coords(&b.eng.setpoint))); }
            b.send(p);
        }
        dt = gaps.next(&mut r, fast);
        if (fam == "late" || (fam == "all" && r.n() < 0.3)) && r.n() < 0.03 { dt = r.r(0.025, 0.2499); if r.n() < 0.7 { dt = r.r(0.025, 0.08); } }
        if fam == "stall" && r.n() < 0.005 { dt = r.r(0.25, 0.4); }
        if fault > 0 {
            fault -= 1;
            let q = b.q; b.tick(dt, BoardState::Fault, &mut r);
            b.j.enable(&q); b.jl.enable(&q); b.g.reset();
        } else {
            if dt >= 0.25 { let q = b.q; b.j.enable(&q); b.jl.enable(&q); b.g.reset(); }
            b.tick(dt, BoardState::On, &mut r);
        }
        if ball {
            // from what is certified: the cone, and the chords between the targets told
            let x = b.eng.setpoint;
            let cone = b.rig.region().dist(&b.tube.coords(&x));
            let off = told.windows(2).rev().take(240).map(|w| dist_to_segment(&x, &w[0], &w[1])).fold(cone, f64::min);
            if off > b.e.off { b.e.off = off; b.e.offat = format!("t {:.4} found {found:.3}", b.t - t0); }
        }
        if trace { println!("{:.6} {:.6} {:?} v {:.1} a {:.0} short {} unv {} mode {:?}", b.t - t0, dt, b.eng.setpoint.map(|v| (v * 1e3).round() / 1e3), b.g.prev_v_deg_s.iter().fold(0.0f64, |m, v| m.max(v.abs())), b.g.last_a.map_or(0.0, |a| a.iter().fold(0.0f64, |m, v| m.max(*v))), b.e.short, b.e.unver, format!("{:?}", b.eng.mode).chars().take(10).collect::<String>()); }
    }
    b.e.what += &format!(" slewed {}", unsafe { judge_slewed(b.j.0) });
    let _ = (b.fake, b.e.peak_nt, matches!(b.eng.mode, ControlMode::Hold { .. }));
    b.e.clone()
}
