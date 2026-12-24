//! LAB (never merged): the streams of `tsl/gen.py` through the engine, and what the board, the belts and the drives see of them.
#![allow(clippy::unwrap_used, clippy::all, clippy::pedantic)]
#![recursion_limit = "512"]
use sp2_core::LEGS;
use sp2_core::engine::{ControlEngine, EngineCmd, TickInput, TiltRegion};
use sp2_core::kin::rot::rpy_matrix;
use sp2_core::kin::{CrankIK, LegGeom};
use sp2_core::tag_grid::{FILTER_DT_MAX_S, filter_spacing_window};
use sp2_core::wire::BoardState;
use std::io::Write;
mod common;
use common::make_status;
type P = [f64; LEGS];
const DT: f64 = 1.0 / 800.0;
const D: f64 = 180.0 / std::f64::consts::PI;

fn vec3(v: &serde_json::Value) -> [f64; 3] {
    std::array::from_fn(|i| v[i].as_f64().unwrap())
}
fn ik() -> CrankIK {
    let doc: serde_json::Value = serde_json::from_str(include_str!("../../../testdata/balance_stream.json")).unwrap();
    let legs = std::array::from_fn(|i| {
        let g = &doc["legs"][i];
        LegGeom { upper: vec3(&g["upper"]), pivot: vec3(&g["pivot"]), e1: vec3(&g["e1"]), e2: vec3(&g["e2"]), w: vec3(&g["w"]), c: g["c"].as_f64().unwrap(), rod: g["rod"].as_f64().unwrap() }
    });
    CrankIK::new(vec3(&doc["center"]), legs)
}

/// The spacings of the daemon's tags, tick `k`.
fn spacing(name: &str, k: usize) -> f64 {
    let (lo, hi) = filter_spacing_window(800.0);
    match name {
        "grid" => DT,
        "late1-4" => if k % 16 == 15 { DT * (2 + (k / 16) % 4) as f64 } else { DT },
        "stalls" => if k % 90 == 89 { hi } else { DT },
        "any" => lo * (hi / lo).powf((k as f64 * 0.618_034).fract()),
        "least-greatest" => if k % 2 == 0 { lo } else { hi },
        "jitter" => [0.65e-3, 1.25e-3, 2.4e-3, 0.7e-3, 1.9e-3][k % 5],
        _ => panic!("{name}"),
    }
}

/// `firmware/g474/core/fw_play.c`: the playout of the last three frames.
#[derive(Clone, Default)]
struct Playout { tag: Vec<f64>, q: Vec<P> }
impl Playout {
    fn put(&mut self, t: f64, q: P) {
        if self.tag.last().is_some_and(|&l| t <= l) { return; }
        if self.tag.len() == 3 { self.tag.remove(0); self.q.remove(0); }
        self.tag.push(t); self.q.push(q);
    }
    fn at(&self, i: usize, h: f64) -> f64 {
        let m = self.tag.len();
        if m == 1 { return self.q[0][i]; }
        let gap = |d: f64| d.max(0.25e-3);
        let (t2, q2) = (self.tag[m - 1], self.q[m - 1][i]);
        let (t1, q1) = (self.tag[m - 2], self.q[m - 2][i]);
        let d12 = (q2 - q1) / gap(t2 - t1);
        let (mut c, mut stop) = (0.0, h);
        if m == 3 {
            let d01 = (q1 - self.q[0][i]) / gap(t1 - self.tag[0]);
            c = (d12 - d01) / gap(t2 - self.tag[0]);
            let turn = if (d12 + c * (t2 - t1)) * d12 <= 0.0 { t2 } else if c * d12 >= 0.0 { f64::INFINITY } else { (t1 + t2) / 2.0 - d12 / (2.0 * c) };
            stop = h.min(turn);
        }
        let curve = |x: f64| (q2 + d12 * (x - t2) + c * (x - t2) * (x - t1), d12 + c * (2.0 * x - t1 - t2));
        if stop - t2 <= 2.5e-3 { return curve(stop).0; }
        let (q, qd) = curve(t2 + 2.5e-3);
        q + qd * (stop.min(t2 + 25e-3) - (t2 + 2.5e-3))
    }
}

/// `hw/servo.py` with F5 acc 0 (kp, kv, td of web/assets/servo.json), a free rotor, motor rad.
const KP: f64 = 450.38590585143635;
const KV: f64 = 388.9553986384117;
const TD: f64 = 0.0008160291397767583;
const AMAX: f64 = 30250.644505471293;
/// One F5 every three drive ticks (`FW_PATTERN`, `FW_DRIVE_TICK`), for the middle of its hold less `FW_LAG`.
const F5_S: f64 = 3.0 * 0.995e-3;

/// The six drives behind the board's playout: motor rad; `win`: the crank's change of speed over 5 and 10 ms (what a belt that gives a little feels).
struct Drives { pl: Playout, th: P, om: P, tar: P, wait: Vec<(f64, P)>, t_srv: f64, t_f5: f64, belt: f64, err: f64, rpm: f64, hist: Vec<f32>, past: std::collections::VecDeque<P>, win: [f64; 2], h5: Vec<f32> }
impl Drives {
    fn new(t: f64, q: P) -> Self {
        let th = q.map(|x| x * 16.0);
        Self { pl: Playout::default(), th, om: [0.0; LEGS], tar: th, wait: vec![], t_srv: t, t_f5: t, belt: 0.0, err: 0.0, rpm: 0.0, hist: vec![], past: Default::default(), win: [0.0; 2], h5: vec![] }
    }
    fn run_to(&mut self, t: f64) {
        while self.t_srv < t {
            if self.t_srv >= self.t_f5 {
                let h = self.t_f5 + 0.5 * F5_S - 2.5e-3;
                let aim: P = std::array::from_fn(|i| 16.0 * self.pl.at(i, h));
                self.wait.push((self.t_srv + TD, aim));
                self.t_f5 += F5_S;
            }
            while self.wait.first().is_some_and(|w| w.0 <= self.t_srv) { self.tar = self.wait.remove(0).1; }
            let mut worst = 0.0f64;
            for i in 0..LEGS {
                let a = (KV * (KP * (self.tar[i] - self.th[i]) - self.om[i])).clamp(-AMAX, AMAX);
                self.om[i] += a * 1e-4;
                self.th[i] += self.om[i] * 1e-4;
                worst = worst.max(a.abs() / 16.0 * D);
                self.err = self.err.max((self.tar[i] - self.th[i]).abs() * D);
                self.rpm = self.rpm.max(self.om[i].abs() / std::f64::consts::TAU * 60.0);
            }
            self.belt = self.belt.max(worst);
            self.hist.push(worst as f32);
            self.past.push_back(self.om);
            for (w, n) in self.win.iter_mut().zip([50usize, 100]) {
                if self.past.len() > n {
                    let old = self.past[self.past.len() - 1 - n];
                    let x = (0..LEGS).map(|i| (self.om[i] - old[i]).abs() / 16.0 * D / (n as f64 * 1e-4)).fold(0.0, f64::max);
                    *w = w.max(x);
                    if n == 50 { self.h5.push(x as f32); }
                }
            }
            if self.past.len() > 101 { self.past.pop_front(); }
            self.t_srv += 1e-4;
        }
    }
}
fn p999(h: &mut [f32]) -> f32 {
    h.sort_by(f32::total_cmp);
    h.get(h.len().saturating_sub(1 + h.len() / 1000)).copied().unwrap_or(0.0)
}

/// What the cranks were checked clean at (host/safety/accel.py): cosine pulses of `a` deg/s^2 that reach `v` deg/s, through the same playout and drives.
#[test]
fn the_pulses_checked_clean() {
    for (a, v) in [(5000.0, 150.0), (4943.0, 150.0), (6000.0, 150.0), (5000.0, 74.27), (4398.0, 74.27)] {
        for space in ["grid", "late1-4", "stalls"] {
            // speed v (1 - cos(w t)) / 2: its acceleration's peak v w / 2 = a
            let w = 2.0 * a / v;
            let at = |t: f64| ((v / 2.0 * (t - (w * t).sin() / w)) / D).max(0.0);
            let mut d = Drives::new(0.0, [0.0; LEGS]);
            d.pl.put(0.0, [0.0; LEGS]);
            let (mut t, mut k) = (0.0, 0);
            while t < 4.0 {
                let dt = spacing(space, k);
                k += 1;
                t += dt;
                d.run_to(t);
                d.pl.put(t, [f64::from(at(t) as f32); LEGS]);
            }
            println!("PULSE {a} deg/s2 {v} deg/s {space}: belt {:.0} p99.9 {:.0} | over 5 ms {:.0} p99.9 {:.0} over 10 ms {:.0} | err {:.1} rpm {:.0}", d.belt, p999(&mut d.hist.clone()), d.win[0], p999(&mut d.h5.clone()), d.win[1], d.err, d.rpm);
        }
    }
}

struct Run { name: String, doc: serde_json::Value }

fn play(run: &Run, space: &str, trim: bool, ik: &CrankIK) -> serde_json::Value {
    let d = &run.doc;
    let (home, pivot, cap) = (vec3(&d["home"]), vec3(&d["pivot"]), d["cap"].as_f64().unwrap());
    let num = |k: &str| -> Vec<f64> { d[k].as_array().unwrap().iter().map(|v| v.as_f64().unwrap()).collect() };
    let (ts, roll, pitch) = (num("t"), num("roll"), num("pitch"));
    let tilted = |r0: f64, p0: f64| -> P {
        let (r, c) = (rpy_matrix(r0, p0, 0.0), pivot);
        let at = |i: usize| home[i] + c[i] - (r[3 * i] * c[0] + r[3 * i + 1] * c[1] + r[3 * i + 2] * c[2]);
        [at(0), at(1), at(2), r0, p0, 0.0]
    };
    let start = tilted(roll[0], pitch[0]);
    let mut q = ik.solve(&start, None, None).unwrap();
    let mut eng = ControlEngine::new(ik.clone(), None, 800.0, 64);
    let (mut t, mut seq) = (0.0f64, 0u16);
    let mut tick = |eng: &mut ControlEngine, t: f64, st: BoardState, q: &P| {
        let out = eng.step(TickInput { t, link_t: t, link_up: true, status: Some(make_status(seq, st, t, *q)), emergency_stop: false });
        seq = seq.wrapping_add(1);
        out
    };
    for st in [BoardState::Off, BoardState::Off, BoardState::On, BoardState::On, BoardState::On] {
        t += DT;
        let o = tick(&mut eng, t, st, &q);
        if let Some(s) = o.send_q { q = s; }
    }
    assert!(eng.apply_cmd(EngineCmd::StreamRegion(TiltRegion::new(home, pivot, cap))));
    let t0 = t;
    let (mut next, mut k) = (0usize, 0usize);
    // what the board reads: tags to the µs, angles as f32
    let us = |t: f64| (t * 1e6).round() / 1e6;
    let f32s = |q: &P| -> P { q.map(|x| f64::from(x as f32)) };
    let mut last: Vec<(f64, P)> = vec![];
    let mut with: Vec<(f64, P)> = vec![]; // and with two ramps on top, each turning the crank the way the filter does
    let (mut off, mut offv) = ([0.0f64; LEGS], [0.0f64; LEGS]);
    let (mut a_peak, mut a2_peak, mut stride, mut stride2, mut v_peak) = (0.0f64, 0.0f64, 0.0f64, 0.0f64, 0.0f64);
    let (mut over3, mut over4, mut n) = (0u32, 0u32, 0u32);
    let mut trip = String::new();
    let mut ideal = [[eng.setpoint[3], 0.0], [eng.setpoint[4], 0.0]];
    let (mut path, mut ipath): (Vec<[f64; 3]>, Vec<[f64; 3]>) = (vec![], vec![]);
    let mut clip_s = 0.0f64;
    let mut far_ideal = 0.0f64;
    let mut far_q = 0.0f64;
    // the drives
    let mut dr = Drives::new(t, q);
    dr.pl.put(us(t), q);
    let reading = |a: &[(f64, P)]| -> f64 {
        let (d1, d2) = (a[1].0 - a[0].0, a[2].0 - a[1].0);
        (0..LEGS).map(|i| (((a[2].1[i] - a[1].1[i]) / d2 - (a[1].1[i] - a[0].1[i]) / d1).abs() / (0.5 * (d1 + d2))) * D).fold(0.0, f64::max)
    };
    let mut sign = 1.0;
    let end = ts[ts.len() - 1];
    while next < ts.len() {
        let dt = spacing(space, k);
        while next < ts.len() && ts[next] <= t + dt - t0 {
            let ok = eng.apply_cmd(EngineCmd::SetPoseTarget { pose: tilted(roll[next], pitch[next]), expires_at: ts[next] + t0 + 0.05 });
            assert!(ok);
            next += 1;
        }
        if trim && k % 80 == 0 {
            sign = -sign;
            let cal = std::array::from_fn(|i| sign * 0.02 * if i % 2 == 0 { 1.0 } else { -1.0 });
            eng.apply_cmd(EngineCmd::SetCalZero(Some(cal)));
        }
        t += dt;
        let out = tick(&mut eng, t, BoardState::On, &q);
        k += 1;
        if let Some(g) = out.tripped { trip = format!("{g:?}"); break; }
        let Some(sent) = out.send_q else { trip = "nothing sent".into(); break; };
        // the drives, up to this tick's arrival
        dr.run_to(t);
        let (tag, s32) = (us(t), f32s(&sent));
        dr.pl.put(tag, s32);
        // the frame against the last
        let turned = (0..LEGS).map(|i| (sent[i] - q[i]).abs() * D).fold(0.0, f64::max);
        stride = stride.max(turned);
        v_peak = v_peak.max(turned / dt);
        // two ramps the worst way: each a velocity of at most RAMP, stepped by RAMP_ACC, over a span cut to 4 periods (safety/switch.rs, engine/trim.rs)
        let span = dt.min(4.0 * DT);
        if last.len() >= 2 {
            let (a, b) = (&last[last.len() - 2], &last[last.len() - 1]);
            for i in 0..LEGS {
                let acc = (s32[i] - b.1[i]) / (tag - b.0) - (b.1[i] - a.1[i]) / (b.0 - a.0);
                offv[i] = (offv[i] + acc.signum() * 2.0 * span).clamp(-0.1, 0.1);
                off[i] += offv[i] * span;
            }
        }
        let on_top: P = std::array::from_fn(|i| f64::from((sent[i] + off[i]) as f32));
        if let Some(b) = with.last() {
            stride2 = stride2.max((0..LEGS).map(|i| (on_top[i] - b.1[i]).abs() * D).fold(0.0, f64::max));
        }
        last.push((tag, s32));
        with.push((tag, on_top));
        if last.len() > 3 { last.remove(0); with.remove(0); }
        if last.len() == 3 {
            let r = reading(&last);
            a_peak = a_peak.max(r);
            a2_peak = a2_peak.max(reading(&with));
            n += 1;
            over3 += u32::from(r > 3000.0);
            over4 += u32::from(r > 4000.0);
        }
        q = sent;
        // the tracker with no limits, on the same targets
        let j = next.max(1) - 1;
        let step = dt.min(FILTER_DT_MAX_S);
        let parts = (step / 1e-4).ceil();
        for (x, u) in ideal.iter_mut().zip([roll[j], pitch[j]]) {
            for _ in 0..parts as usize {
                let h = step / parts;
                x[1] += (135.0 * 135.0 * (u - x[0]) - 270.0 * x[1]) * h;
                x[0] += x[1] * h;
            }
        }
        let sp = eng.setpoint;
        let apart = (sp[3] - ideal[0][0]).hypot(sp[4] - ideal[1][0]);
        far_ideal = far_ideal.max(apart);
        if apart > 0.5 { clip_s += dt; }
        if let Some(iq) = ik.solve(&tilted(ideal[0][0], ideal[1][0]), None, None).ok() {
            if !trim { far_q = (0..LEGS).map(|i| (iq[i] - sent[i]).abs() * D).fold(far_q, f64::max); }
        }
        path.push([t - t0, sp[3], sp[4]]);
        ipath.push([t - t0, ideal[0][0], ideal[1][0]]);
    }
    // how late the plate runs behind the law, over the whole run: the delay whose copy of the law's tilt lies nearest
    let lag = |p: &[[f64; 3]]| -> (f64, f64) {
        let asked = |x: f64| { let j = ts.partition_point(|s| *s <= x).clamp(1, ts.len() - 1); let f = ((x - ts[j - 1]) / (ts[j] - ts[j - 1])).clamp(0.0, 1.0); [roll[j - 1] + f * (roll[j] - roll[j - 1]), pitch[j - 1] + f * (pitch[j] - pitch[j - 1])] };
        let miss = |late: f64| { let s: f64 = p.iter().step_by(2).map(|x| { let a = asked(x[0] - late); (x[1] - a[0]).powi(2) + (x[2] - a[1]).powi(2) }).sum(); (s / (p.len() as f64 / 2.0)).sqrt() };
        (0..120).map(|k| (f64::from(k) * 1e-3, miss(f64::from(k) * 1e-3))).min_by(|a, b| a.1.total_cmp(&b.1)).unwrap()
    };
    let (l, li) = (lag(&path), lag(&ipath));
    let f = eng.lab_filter();
    let o = |x: f64| (x * 1000.0).round() / 1000.0;
    serde_json::json!({
        "file": run.name, "name": d["name"], "law": d["law"], "ball": d["ball"], "ticks": d["ticks"], "space": space, "trim": trim, "omega": o(d["omega"].as_f64().unwrap()),
        "law_v": o(d["law_v"].as_f64().unwrap()), "law_a": o(d["law_a"].as_f64().unwrap()), "gyro": d["gyro"], "secs": o(end), "trip": trip,
        "a": o(a_peak), "a2": o(a2_peak), "over3": o(f64::from(over3) / f64::from(n.max(1))), "over4": o(f64::from(over4) / f64::from(n.max(1))), "stride": o(stride), "stride2": o(stride2), "v": o(v_peak),
        "limited": f.crank_limited(), "tail": f.crank_tail(), "short": f.crank_shortfalls(), "unver": f.crank_unverified(), "budget_out": f.crank_budget_out(), "work": f.crank_work_max(), "ticksn": k, "exits": eng.lab_exits(),
        "behind_ideal": o(far_ideal), "behind_q": o(far_q), "clip_s": o(clip_s), "lag": l.0, "lag_ideal": li.0, "rms": o(l.1), "rms_ideal": o(li.1),
        "belt": o(dr.belt), "belt999": o(f64::from(p999(&mut dr.hist))), "belt5": o(dr.win[0]), "belt5_999": o(f64::from(p999(&mut dr.h5))), "belt10": o(dr.win[1]), "err": o(dr.err), "rpm": o(dr.rpm),
    })
}

#[test]
fn play_the_streams() {
    let Ok(dir) = std::env::var("TSL_IN") else { return };
    let spaces: Vec<String> = std::env::var("TSL_SPACES").unwrap_or("grid".into()).split(',').map(String::from).collect();
    let trims: Vec<bool> = std::env::var("TSL_TRIM").unwrap_or("0".into()).split(',').map(|x| x == "1").collect();
    let mut files: Vec<_> = std::fs::read_dir(&dir).unwrap().map(|e| e.unwrap().path()).filter(|p| p.extension().is_some_and(|x| x == "json")).collect();
    files.sort();
    let ik = ik();
    let next = std::sync::atomic::AtomicUsize::new(0);
    let out = std::sync::Mutex::new(std::fs::File::create(std::env::var("TSL_OUT").unwrap()).unwrap());
    std::thread::scope(|s| {
        for _ in 0..4 {
            s.spawn(|| loop {
                let k = next.fetch_add(1, std::sync::atomic::Ordering::Relaxed);
                let Some(f) = files.get(k) else { break };
                let run = Run { name: f.file_stem().unwrap().to_string_lossy().into(), doc: serde_json::from_str(&std::fs::read_to_string(f).unwrap()).unwrap() };
                for space in &spaces {
                    for &trim in &trims {
                        let r = play(&run, space, trim, &ik);
                        writeln!(out.lock().unwrap(), "{r}").unwrap();
                    }
                }
            });
        }
    });
}
