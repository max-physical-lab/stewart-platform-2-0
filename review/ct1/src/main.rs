//! Reader 1's probe of #2014: how far the plate stands from what is certified, how long it is held, how old its target is.
use sp2_core::engine::{ControlEngine, EngineCmd, StatusSnapshot, TickInput, TiltRegion};
use sp2_core::kin::rot::rpy_matrix;
use sp2_core::kin::{CrankIK, LegGeom};
use sp2_core::tag_grid::filter_spacing_window;
use sp2_core::wire::{BoardState, DriveState, QOK_ALL};
use std::sync::Mutex;
use std::time::{Duration, Instant};

type P = [f64; 6];
const DT: f64 = 1.0 / 800.0;
const TAU: f64 = std::f64::consts::TAU;
const HOST: f64 = 1.0 / 120.0;

struct Rng(u64);
impl Rng {
    fn u(&mut self) -> f64 {
        self.0 = self.0.wrapping_add(0x9E37_79B9_7F4A_7C15);
        let mut z = self.0;
        z = (z ^ (z >> 30)).wrapping_mul(0xBF58_476D_1CE4_E5B9);
        z = (z ^ (z >> 27)).wrapping_mul(0x94D0_49BB_1331_11EB);
        ((z ^ (z >> 31)) >> 11) as f64 / (1u64 << 53) as f64
    }
    fn k(&mut self, n: usize) -> usize {
        ((self.u() * n as f64) as usize).min(n - 1)
    }
}

fn vec3(v: &serde_json::Value) -> [f64; 3] {
    std::array::from_fn(|i| v[i].as_f64().unwrap())
}

#[derive(Clone, Copy)]
struct Rig {
    ik: CrankIK,
    home: [f64; 3],
    pivot: [f64; 3],
    cap: f64,
}

fn doc() -> serde_json::Value {
    serde_json::from_str(include_str!("../../../rtcore/testdata/balance_stream.json")).unwrap()
}

fn rig(doc: &serde_json::Value) -> Rig {
    let legs = std::array::from_fn(|i| {
        let g = &doc["legs"][i];
        LegGeom {
            upper: vec3(&g["upper"]),
            pivot: vec3(&g["pivot"]),
            e1: vec3(&g["e1"]),
            e2: vec3(&g["e2"]),
            w: vec3(&g["w"]),
            c: g["c"].as_f64().unwrap(),
            rod: g["rod"].as_f64().unwrap(),
        }
    });
    Rig { ik: CrankIK::new(vec3(&doc["center"]), legs), home: vec3(&doc["home"]), pivot: vec3(&doc["pivot"]), cap: doc["cap_deg"].as_f64().unwrap() }
}

fn lean(r: f64, p: f64) -> f64 {
    (r.to_radians().cos() * p.to_radians().cos()).clamp(-1.0, 1.0).acos().to_degrees()
}

fn turned(a: &[f64; 9], b: &[f64; 9]) -> f64 {
    let f: f64 = a.iter().zip(b).map(|(x, y)| (x - y).powi(2)).sum::<f64>().sqrt();
    2.0 * (f / 8f64.sqrt()).min(1.0).asin()
}

impl Rig {
    fn tilted(&self, roll: f64, pitch: f64) -> P {
        let r = rpy_matrix(roll, pitch, 0.0);
        let c = self.pivot;
        let at = |i: usize| self.home[i] + c[i] - (r[3 * i] * c[0] + r[3 * i + 1] * c[1] + r[3 * i + 2] * c[2]);
        [at(0), at(1), at(2), roll, pitch, 0.0]
    }
    /// The plate leaning by exactly `l` deg toward `az` (rad).
    fn leaned(&self, l: f64, az: f64) -> P {
        let (s, c) = az.sin_cos();
        let mut k = l;
        for _ in 0..20 {
            let is = lean(k * c, k * s);
            if is > 1e-9 {
                k *= l / is;
            }
        }
        self.tilted(k * c, k * s)
    }
    fn region(&self) -> TiltRegion {
        TiltRegion::new(self.home, self.pivot, self.cap).unwrap()
    }
    /// The ruler of the cone (mm): how far the ball's pivot of the plate stands from home, and the lean past the cap at 150 mm/rad and the pivot's arm.
    fn off_cone(&self, x: &P) -> f64 {
        let r = rpy_matrix(x[3], x[4], x[5]);
        let c = self.pivot;
        let d: [f64; 3] = std::array::from_fn(|i| x[i] - c[i] + (r[3 * i] * c[0] + r[3 * i + 1] * c[1] + r[3 * i + 2] * c[2]) - self.home[i]);
        let l = r[8].clamp(-1.0, 1.0).acos().to_degrees();
        let arm = c.iter().map(|v| v * v).sum::<f64>().sqrt();
        let yaw = if x[5].abs() > 1e-9 { x[5].abs() } else { 0.0 };
        d.iter().map(|v| v * v).sum::<f64>().sqrt() + (150.0 + arm) * ((l - self.cap).max(0.0) + yaw).to_radians()
    }
    fn reached(&self, x: &P) -> bool {
        self.ik.solve(x, None, None).is_ok()
    }
}

fn ball(a: &P, b: &P) -> f64 {
    let d = (0..3).map(|i| (a[i] - b[i]).powi(2)).sum::<f64>().sqrt();
    d + 150.0 * turned(&rpy_matrix(a[3], a[4], a[5]), &rpy_matrix(b[3], b[4], b[5]))
}

/// The distance of `x` from the straight way between `a` and `b` at its nearest point in scaled coordinates (quick, never too small).
fn quick(x: &P, a: &P, b: &P) -> f64 {
    let k = [1.0, 1.0, 1.0, 2.618, 2.618, 2.618];
    let (mut dd, mut xd) = (0.0, 0.0);
    for i in 0..6 {
        let d = (b[i] - a[i]) * k[i];
        dd += d * d;
        xd += d * (x[i] - a[i]) * k[i];
    }
    let s = if dd > 1e-20 { (xd / dd).clamp(0.0, 1.0) } else { 0.0 };
    ball(x, &std::array::from_fn(|i| a[i] + s * (b[i] - a[i])))
}

/// The least distance of `x` from the straight ways between the poses told (the last 400).
fn off_ways(x: &P, told: &[P]) -> f64 {
    let own = ball(x, told.last().unwrap());
    let near = told.windows(2).rev().take(400).map(|w| (quick(x, &w[0], &w[1]), w)).min_by(|a, b| a.0.total_cmp(&b.0));
    near.map_or(own, |(d, w)| if d > 0.5 { d.min(off_chord(x, &w[0], &w[1])).min(own) } else { d })
}

/// The least distance of `x` from the straight way between the poses `a`, `b`, by search along it.
fn off_chord(x: &P, a: &P, b: &P) -> f64 {
    let at = |s: f64| -> P { std::array::from_fn(|i| a[i] + s * (b[i] - a[i])) };
    let (mut best, mut at_s) = (f64::INFINITY, 0.0);
    for k in 0..=24 {
        let s = f64::from(k) / 24.0;
        let d = ball(x, &at(s));
        if d < best {
            (best, at_s) = (d, s);
        }
    }
    let (mut lo, mut hi) = ((at_s - 1.0 / 24.0).max(0.0), (at_s + 1.0 / 24.0).min(1.0));
    for _ in 0..30 {
        let (m, n) = (lo + (hi - lo) / 3.0, hi - (hi - lo) / 3.0);
        if ball(x, &at(m)) < ball(x, &at(n)) { hi = n } else { lo = m }
    }
    best.min(ball(x, &at(0.5 * (lo + hi))))
}

#[derive(Clone, Copy, PartialEq, Debug)]
enum Word {
    Same,
    None,
    Other,
    Again,
}

#[derive(Clone, Copy, Debug)]
struct Told {
    t: f64,
    pose: P,
    word: Word,
}

#[derive(Clone, Debug, Default)]
struct Seen {
    /// mm from what is certified: the cone (vouched for or not) and the ways between the targets; and with the cone only while it is in force
    off: f64,
    at: f64,
    free_at: bool,
    off_vouched: f64,
    held: u32,
    hold: f64,
    hold_now: f64,
    lone: u32,
    age: f64,
    ages: Vec<f32>,
    over: f64,
    peak_v: f64,
    exits: u64,
    unver: u64,
    short: u64,
    cut: u64,
    trip: Option<String>,
    ticks: u32,
    left: f64,
    chain_v: f64,
}

struct Bench {
    rig: Rig,
    eng: ControlEngine,
    t: f64,
    seq: u16,
    q: P,
    told: Vec<P>,
    cone_word: bool,
    s: Seen,
    trace: bool,
}

/// How old a command a balance stands (control/loopmargin.py, the law of 2026-12-24), s.
const MARGIN_S: f64 = 0.116;

impl Bench {
    fn at(rig: Rig, pose: &P) -> Option<Self> {
        let q = rig.ik.solve(pose, None, None).ok()?;
        let mut b = Self { rig, eng: ControlEngine::new(rig.ik, None, 800.0, 64), t: 100.0, seq: 0, q, told: vec![*pose], cone_word: false, s: Seen::default(), trace: false };
        for s in [BoardState::Off, BoardState::Off, BoardState::On, BoardState::On] {
            b.tick(DT, s);
        }
        b.s = Seen::default();
        Some(b)
    }
    fn say(&mut self, w: Word) {
        let region = match w {
            Word::Same => return,
            Word::None => None,
            Word::Other => Some(TiltRegion::new(self.rig.home, [0.0, 0.0, self.rig.pivot[2] - 12.0], 20.0).unwrap()),
            Word::Again => Some(self.rig.region()),
        };
        self.cone_word = w == Word::Again;
        self.eng.apply_cmd(EngineCmd::StreamRegion(region));
    }
    fn send(&mut self, pose: P) -> bool {
        let took = self.eng.apply_cmd(EngineCmd::SetPoseTarget { pose, expires_at: self.t + 0.1 });
        if took && self.told.last() != Some(&pose) {
            self.told.push(pose);
        }
        took
    }
    fn tick(&mut self, dt: f64, state: BoardState) {
        self.t += dt;
        let status = StatusSnapshot {
            seq: self.seq,
            board_state: state,
            drives: [if state == BoardState::On { DriveState::On } else { DriveState::Off }; 6],
            clearable: true,
            now_s: self.t,
            off_s: 0.0,
            t_s: [self.t; 6],
            q_rad: self.q,
            qok: QOK_ALL,
            tgt: self.seq,
            ack: self.seq,
            cfg: 1,
            fw: 1,
            back_mask: None,
        };
        let out = self.eng.step(TickInput { t: self.t, link_t: self.t, link_up: true, status: Some(status), emergency_stop: false });
        self.seq = self.seq.wrapping_add(1);
        if let Some(t) = out.tripped
            && self.s.trip.is_none()
        {
            self.s.trip = Some(format!("{t}"));
        }
        if let Some(sent) = out.send_q {
            self.q = sent;
        }
        let x = self.eng.setpoint;
        let (_, v, direct, len, _) = self.eng.ct1_state();
        let speed = 244.925 * v[3].hypot(v[4]).to_radians() + (v[0] * v[0] + v[1] * v[1] + v[2] * v[2]).sqrt();
        let cone = self.rig.off_cone(&x);
        let ways = if cone > 0.5 || !self.cone_word {
            off_ways(&x, &self.told)
        } else {
            f64::INFINITY
        };
        let off = cone.min(ways);
        let vouched = if self.cone_word { off } else { ways };
        let s = &mut self.s;
        s.ticks += 1;
        s.peak_v = s.peak_v.max(speed);
        if off > s.off {
            (s.off, s.at, s.free_at) = (off, self.t, direct);
        }
        s.off_vouched = s.off_vouched.max(vouched);
        if direct && len > 1 {
            s.held += 1;
            s.hold_now += dt;
            s.hold = s.hold.max(s.hold_now);
        } else {
            s.hold_now = 0.0;
        }
        if !direct {
            s.lone += 1;
            s.chain_v = s.chain_v.max(speed);
        }
        if out.aim_age_s.is_finite() {
            s.age = s.age.max(out.aim_age_s);
            s.ages.push(out.aim_age_s as f32);
            if out.aim_age_s > MARGIN_S {
                s.over += dt;
            }
        }
        (s.exits, s.unver, s.short, s.cut) = (out.tube_exits, out.crank_unverified, out.crank_shortfalls, out.crank_budget_out);
        if self.trace {
            println!(
                "t {:.5} dt {:.5} x {:.3} {:.3} | {:.3} {:.3} {:.3} v {:.1} {:.1} speed {:.0} off {:.3} cone {:.3} vouched {:.3} {} len {} age {:.1} ms exits {} unver {} short {}",
                self.t - 100.005, dt, x[3], x[4], x[0], x[1], x[2], v[3], v[4], speed, off, cone, vouched,
                if direct { if len > 1 { "HELD" } else { "free" } } else { "chain" }, len, out.aim_age_s * 1e3, out.tube_exits, out.crank_unverified, out.crank_shortfalls
            );
        }
    }
}

/// Plays `told` (each at its time, sent again at the host's rate till the next), ticks at `spacing(k)`, until the plate rests at the last one or `after` s after it.
fn play(rig: Rig, told: &[Told], spacing: &dyn Fn(usize) -> f64, after: f64, trace: bool) -> Option<Seen> {
    let mut b = Bench::at(rig, &told[0].pose)?;
    b.trace = trace;
    b.say(Word::Again);
    let (t0, mut next, mut sent) = (b.t, 0, -1.0);
    let last = told.last().unwrap();
    for k in 0.. {
        let t = b.t - t0;
        let mut fresh = false;
        while next < told.len() && told[next].t <= t + 1e-9 {
            b.say(told[next].word);
            next += 1;
            fresh = true;
        }
        if fresh || t - sent >= HOST - 1e-9 {
            if trace && fresh {
                println!("target {next} at {t:.5}: {:?}", told[next - 1]);
            }
            b.send(told[next - 1].pose);
            sent = t;
        }
        b.tick(spacing(k), BoardState::On);
        if b.s.trip.is_some() {
            break;
        }
        if next == told.len() {
            let left = ball(&b.eng.setpoint, &last.pose);
            b.s.left = left;
            if left < 1e-3 || t > last.t + after {
                break;
            }
        }
    }
    Some(b.s)
}

const NT: usize = 8;
const ND: usize = 40;
const N: usize = 2 + 5 * NT + ND;
type G = [f64; N];

#[derive(Clone, Copy)]
struct How {
    grid: bool,
    host: bool,
    nt: usize,
    words: bool,
}

/// What a genome says: 2 genes where it starts, 5 a target (gap, lean, azimuth, how far off the cone, word), then the spacings of the first ticks.
fn decode(rig: Rig, g: &G, how: How) -> Vec<Told> {
    let start = rig.leaned(rig.cap * g[0].sqrt(), g[1] * TAU);
    let mut told = vec![Told { t: 0.0, pose: start, word: Word::Same }];
    let mut t = 0.0;
    for k in 0..how.nt {
        let u = &g[2 + 5 * k..7 + 5 * k];
        let least: f64 = if how.host { HOST } else { DT };
        t += least * (0.25 / least).powf(u[0]);
        if how.host {
            t = (t / HOST).round() * HOST;
        }
        let l = if u[1] > 0.5 { 1.0 } else { (2.0 * u[1]).sqrt() };
        let far = |u: f64, most: f64| 0.0101 * (most / 0.0101).powf(u);
        let mut pose = rig.leaned(rig.cap * l, u[2] * TAU);
        if u[3] > 0.7 {
            let (by, az) = (far((u[3] - 0.7) / 0.3, 8.0), (u[3] * 1e4).fract() * TAU);
            pose[0] += by * az.cos();
            pose[1] += by * az.sin();
        } else if u[3] > 0.4 {
            pose = rig.leaned(rig.cap + (far((u[3] - 0.4) / 0.3, 4.0) / 244.925).to_degrees(), u[2] * TAU);
        }
        if !rig.reached(&pose) {
            pose = rig.leaned(rig.cap * l, u[2] * TAU);
        }
        let word = match u[4] {
            _ if !how.words => Word::Same,
            u if u < 0.6 => Word::Same,
            u if u < 0.75 => Word::None,
            u if u < 0.85 => Word::Other,
            _ => Word::Again,
        };
        told.push(Told { t, pose, word });
    }
    told
}

fn run(rig: Rig, g: &G, how: How, trace: bool) -> Seen {
    let told = decode(rig, g, how);
    let (lo, hi) = filter_spacing_window(800.0);
    let spacing = |k: usize| if how.grid || k >= ND { DT } else { (lo * (hi / lo).powf(g[N - ND + k])).clamp(lo, hi) };
    play(rig, &told, &spacing, 1.5, trace).unwrap_or_default()
}

fn score(goal: &str, s: &Seen) -> f64 {
    let trip = if s.trip.is_some() { 1e3 } else { 0.0 };
    match goal {
        "off" => trip + s.off,
        "vouched" => trip + s.off_vouched,
        "hold" => s.hold,
        "stuck" => s.left,
        "work" => trip + (s.unver + s.short) as f64 + 1e-3 * s.cut as f64,
        _ => panic!("{goal}?"),
    }
}

fn brief(s: &Seen) -> String {
    format!(
        "off {:.3} mm at {:.4} s ({}), vouched {:.3}, held {} ticks, longest {:.4} s, chain {} ticks (to {:.0} mm/s), age {:.0} ms, exits {} unver {} short {} cut {} trip {:?} left {:.4}",
        s.off, s.at - 100.005, if s.free_at { "held or free" } else { "chain" }, s.off_vouched, s.held, s.hold, s.lone, s.chain_v, s.age * 1e3, s.exits, s.unver, s.short, s.cut, s.trip, s.left
    )
}

fn how_of(a: &str) -> How {
    let nt = a.chars().filter(char::is_ascii_digit).collect::<String>().parse().unwrap_or(NT);
    How { grid: a.contains('g'), host: a.contains('h'), words: a.contains('w'), nt: nt.min(NT) }
}

/// Evolution (rand-to-best differences, restarts), four islands: evo GOAL HOW SECONDS SEED. HOW: g grid ticks only, h the host's 120 Hz, w words change, digit: targets
fn evo(rig: Rig, a: &[String]) {
    let (goal, how, secs, seed) = (a[0].as_str(), how_of(&a[1]), a[2].parse::<u64>().unwrap(), a[3].parse::<u64>().unwrap());
    let end = Instant::now() + Duration::from_secs(secs);
    let found: Mutex<Vec<(f64, G, Seen)>> = Mutex::new(vec![]);
    let all = Mutex::new((0u64, 0u64, 0u64, 0u64, 0.0f64, 0.0f64, 0u64, 0u64));
    let live: Vec<usize> = (0..N).filter(|&i| i < 2 + 5 * how.nt || !how.grid && i >= N - ND).collect();
    std::thread::scope(|sc| {
        for island in 0..4u64 {
            let (found, all, live) = (&found, &all, &live);
            std::thread::Builder::new().stack_size(64 << 20).spawn_scoped(sc, move || {
                let mut r = Rng(seed.wrapping_mul(1009) + island + 1);
                let ask = |g: &G| {
                    let mut s = run(rig, g, how, false);
                    s.ages = vec![];
                    let mut l = all.lock().unwrap();
                    *l = (l.0 + 1, l.1 + s.unver, l.2 + s.short, l.3 + u64::from(s.trip.is_some()), l.4.max(s.off), l.5.max(s.hold), l.6 + u64::from(s.off > 1.5), l.7 + u64::from(s.off > 0.76));
                    (score(goal, &s), s)
                };
                while Instant::now() < end {
                    const POP: usize = 48;
                    let mut pop: Vec<(f64, G, Seen)> = (0..POP).map(|_| { let g: G = std::array::from_fn(|_| r.u()); let (f, s) = ask(&g); (f, g, s) }).collect();
                    let (mut top, mut stale) = (f64::MIN, 0);
                    while stale < 45 && Instant::now() < end {
                        pop.sort_by(|a, b| b.0.total_cmp(&a.0));
                        for i in 0..POP {
                            let (f, cr) = (0.2 + 0.7 * r.u(), if r.u() < 0.6 { 0.12 } else { 0.8 });
                            let (p, x, y, must) = (r.k(8), r.k(POP), r.k(POP), live[r.k(live.len())]);
                            let mut g = pop[i].1;
                            for &j in live {
                                if j == must || r.u() < cr {
                                    let v = pop[i].1[j] + f * (pop[p].1[j] - pop[i].1[j]) + f * (pop[x].1[j] - pop[y].1[j]) + if r.u() < 0.05 { 0.02 * (r.u() - 0.5) } else { 0.0 };
                                    g[j] = if r.u() < 0.02 { r.u() } else { v - v.floor() };
                                }
                            }
                            let (v, s) = ask(&g);
                            if v >= pop[i].0 {
                                pop[i] = (v, g, s);
                            }
                        }
                        let now = pop.iter().map(|p| p.0).fold(f64::MIN, f64::max);
                        if now > top + 1e-4 * top.abs() { top = now; stale = 0 } else { stale += 1 }
                    }
                    pop.sort_by(|a, b| b.0.total_cmp(&a.0));
                    found.lock().unwrap().push(pop.swap_remove(0));
                }
            }).unwrap();
        }
    });
    let mut found = found.into_inner().unwrap();
    found.sort_by(|a, b| b.0.total_cmp(&a.0));
    let l = all.into_inner().unwrap();
    println!("evo {} {} seed {seed}: {} streams, {} climbs; over them unver {} short {} trips {}, off {:.3} mm, hold {:.4} s; over 1.5 mm {}, over 0.76 mm {}", goal, a[1], l.0, found.len(), l.1, l.2, l.3, l.4, l.5, l.6, l.7);
    println!("tops {:?}", found.iter().take(12).map(|b| (b.0 * 1e3).round() / 1e3).collect::<Vec<_>>());
    for (_, g, s) in found.iter().take(3) {
        println!("  {}", brief(s));
        for d in decode(rig, g, how) {
            println!("    {:.5} s roll {:.3} pitch {:.3} at {:.3} {:.3} {:.3} (off the cone {:.4}) {:?}", d.t, d.pose[3], d.pose[4], d.pose[0], d.pose[1], d.pose[2], rig.off_cone(&d.pose), d.word);
        }
        println!("  GENE {} {}", a[1], g.iter().map(|v| format!("{v}")).collect::<Vec<_>>().join(" "));
    }
}

/// The two streams of the issue (genomes of review/cbm hunt, goal chain, decoded here), at their own spacings and at the machine's tick.
fn known(rig: Rig, trace: bool) {
    for seed in [4, 5] {
        let text = std::fs::read_to_string(format!("gene-h4-chain-{seed}.txt")).unwrap();
        let g: Vec<f64> = text.split_whitespace().map(|v| v.parse().unwrap()).collect();
        let (lo, hi) = filter_spacing_window(800.0);
        const NT: usize = 7;
        const ND: usize = 72;
        let start = rig.leaned(rig.cap * 0.98 * g[0].sqrt(), g[1] * TAU);
        for past in [None, Some(0.0), Some(0.0101), Some(0.02), Some(0.05), Some(1.0)] {
            let (mut told, mut at) = (vec![Told { t: 0.0, pose: start, word: Word::Same }], 0.0);
            for k in 0..NT {
                let u = &g[2 + 3 * k..5 + 3 * k];
                let off = if u[1] > 0.5 { past.unwrap_or((u[1] - 0.5) * 0.1) } else { 0.0 };
                let share = if u[1] > 0.4 { 1.0 - 1e-12 } else { (u[1] / 0.4).sqrt() };
                told.push(Told { t: at, pose: rig.leaned(rig.cap * share + (off / 244.925).to_degrees(), u[2] * TAU), word: Word::Same });
                at += 0.004 * 60f64.powf(u[0]);
            }
            let own = |k: usize| if k < ND { (lo * (hi / lo).powf(g[g.len() - ND + k])).clamp(lo, hi) } else { DT };
            let ways: [(&str, &dyn Fn(usize) -> f64); 3] = [("own spacings", &own), ("1.25 ms", &|_| DT), ("shortest", &|_| lo)];
            for (what, spacing) in ways {
                let s = play(rig, &told, spacing, 1.5, trace && past.is_none()).unwrap();
                println!("known {seed} past {past:?}, {what}: {}", brief(&s));
            }
        }
    }
}

/// The plate at speed toward the cap, a target in the cone that lies on its line (behind it, or just ahead), then one a hair past that one: nothing lies across.
fn line(rig: Rig, step: f64) {
    let gaps = [DT, HOST];
    let mut jobs = vec![];
    for gap in gaps {
        for end in ["nudged", "word", "past"] {
            for deg in (0..360).step_by(6) {
                jobs.push((gap, end, f64::from(deg)));
            }
        }
    }
    let next = std::sync::atomic::AtomicUsize::new(0);
    let best: Mutex<Vec<(f64, String, Seen)>> = Mutex::new(vec![]);
    std::thread::scope(|sc| {
        for _ in 0..4 {
            sc.spawn(|| loop {
                let k = next.fetch_add(1, std::sync::atomic::Ordering::Relaxed);
                let Some(&(gap, end, deg)) = jobs.get(k) else { break };
                let az = deg.to_radians();
                let (from, to) = (rig.leaned(rig.cap * 0.999, az + 0.5 * TAU), rig.leaned(rig.cap * 0.999_999, az));
                let mut top: Option<(f64, String, Seen)> = None;
                let mut turn = 0.15;
                while turn < 0.95 {
                    // the target on its line: a share of the way
                    for back in [-0.98, -0.5, 0.0, 0.5, 0.8, 0.9, 0.95] {
                        let l = rig.leaned(rig.cap * f64::abs(back), if back < 0.0 { az + 0.5 * TAU } else { az });
                        let mut out = l;
                        let mut word = Word::Same;
                        match end {
                            "nudged" => out[0] += 0.02,
                            "word" => word = Word::None,
                            _ => { if back > -0.9 { continue; } out = rig.leaned(rig.cap + (0.02f64 / 244.925).to_degrees(), az + 0.5 * TAU); }
                        }
                        let l = if end == "past" { rig.leaned(rig.cap * 0.999_999, az + 0.5 * TAU) } else { l };
                        let told = [Told { t: 0.0, pose: from, word: Word::Same }, Told { t: 0.01, pose: to, word: Word::Same }, Told { t: 0.01 + turn, pose: l, word: Word::Same }, Told { t: 0.01 + turn + gap, pose: out, word }];
                        let Some(mut s) = play(rig, &told, &|_| DT, 1.0, false) else { continue };
                        s.ages = vec![];
                        if top.as_ref().is_none_or(|b| s.off > b.0) {
                            top = Some((s.off, format!("gap {:.2} ms, {end}, toward {deg} deg, turned after {turn:.4} s to {back} of the cap", gap * 1e3), s));
                        }
                    }
                    turn += step;
                }
                best.lock().unwrap().push(top.unwrap());
            });
        }
    });
    let mut best = best.into_inner().unwrap();
    best.sort_by(|a, b| b.0.total_cmp(&a.0));
    for gap in gaps {
        for end in ["nudged", "word", "past"] {
            let tag = format!("gap {:.2} ms, {end}", gap * 1e3);
            for (_, what, s) in best.iter().filter(|b| b.1.starts_with(&tag)).take(3) {
                println!("line: {what}: {}", brief(s));
            }
        }
    }
}

fn shares(ages: &mut [f32]) -> String {
    if ages.is_empty() {
        return "-".into();
    }
    ages.sort_by(f32::total_cmp);
    let at = |p: f64| ages[((ages.len() - 1) as f64 * p) as usize] * 1e3;
    format!("age ms p50 {:.1} p90 {:.1} p99 {:.1} max {:.1}", at(0.5), at(0.9), at(0.99), at(1.0))
}

/// Ordinary balances: the streams of FILES (lines `name t roll pitch`) and the two of REAL in the repository, alone, and with a nudge begun every `every` s of them.
fn delay(rig: Rig, doc: &serde_json::Value, every: f64, files: &[String]) {
    let mut streams: Vec<(String, Vec<(f64, f64, f64)>)> = ["a", "b"].iter().map(|n| (format!("REAL-{n}"), doc[n].as_array().unwrap().iter().map(|r| { let [t, a, b] = vec3(r); (t, a, b) }).collect())).collect();
    for f in files {
        for ln in std::fs::read_to_string(f).unwrap().lines() {
            let w: Vec<&str> = ln.split_whitespace().collect();
            let row = (w[1].parse().unwrap(), w[2].parse().unwrap(), w[3].parse().unwrap());
            match streams.last_mut() {
                Some(s) if s.0 == w[0] => s.1.push(row),
                _ => streams.push((w[0].into(), vec![row])),
            }
        }
    }
    let mut jobs = vec![];
    for (i, s) in streams.iter().enumerate() {
        jobs.push((i, None));
        let end = s.1.last().unwrap().0;
        let mut at = 0.0;
        while at < end - 0.2 {
            jobs.push((i, Some(at)));
            at += every;
        }
    }
    let next = std::sync::atomic::AtomicUsize::new(0);
    let done: Mutex<Vec<(usize, Option<f64>, Seen)>> = Mutex::new(vec![]);
    std::thread::scope(|sc| {
        for _ in 0..4 {
            sc.spawn(|| loop {
                let k = next.fetch_add(1, std::sync::atomic::Ordering::Relaxed);
                let Some(&(i, at)) = jobs.get(k) else { break };
                let told: Vec<Told> = streams[i].1.iter().filter(|r| at.is_none_or(|a| r.0 > a - 0.5 && r.0 < a + 2.0)).map(|&(t, r, p)| {
                    let l = lean(r, p);
                    let k = if l > rig.cap { rig.cap / l * (1.0 - 1e-9) } else { 1.0 };
                    let mut pose = rig.tilted(r * k, p * k);
                    if let Some(a) = at && (0.0..1.0).contains(&(t - a)) {
                        let s = t - a;
                        pose[0] += 6.0 * 64.0 * (s * (1.0 - s)).powi(3);
                    }
                    Told { t, pose, word: Word::Same }
                }).collect();
                let t0 = told[0].t;
                let told: Vec<Told> = told.into_iter().map(|d| Told { t: d.t - t0, ..d }).collect();
                if let Some(s) = play(rig, &told, &|_| DT, 0.0, false) {
                    done.lock().unwrap().push((i, at, s));
                }
            });
        }
    });
    let mut done = done.into_inner().unwrap();
    done.sort_by(|a, b| (a.0, a.1.unwrap_or(-1.0)).partial_cmp(&(b.0, b.1.unwrap_or(-1.0))).unwrap());
    for nudged in [false, true] {
        let mut ages: Vec<f32> = done.iter().filter(|d| d.1.is_some() == nudged).flat_map(|d| d.2.ages.iter().copied()).collect();
        let of: Vec<&(usize, Option<f64>, Seen)> = done.iter().filter(|d| d.1.is_some() == nudged).collect();
        let ticks: u32 = of.iter().map(|d| d.2.ticks).sum();
        let most = |f: &dyn Fn(&Seen) -> f64| of.iter().map(|d| f(&d.2)).fold(0.0, f64::max);
        println!(
            "delay {}: {} runs, {ticks} ticks, held {} ({} runs), chain {}, longest hold {:.4} s; {}; longest over the margin {:.3} s; off {:.3} mm, vouched {:.3}, exits {} unver {} short {} trips {}",
            if nudged { "nudged" } else { "alone" }, of.len(), of.iter().map(|d| d.2.held).sum::<u32>(), of.iter().filter(|d| d.2.held > 0).count(), of.iter().map(|d| d.2.lone).sum::<u32>(),
            most(&|s| s.hold), shares(&mut ages), most(&|s| s.over), most(&|s| s.off), most(&|s| s.off_vouched), of.iter().map(|d| d.2.exits).sum::<u64>(), of.iter().map(|d| d.2.unver).sum::<u64>(), of.iter().map(|d| d.2.short).sum::<u64>(), of.iter().filter(|d| d.2.trip.is_some()).count()
        );
        let mut of = of;
        let by: [(&str, fn(&Seen) -> f64); 3] = [("age", |s| s.age), ("hold", |s| s.hold), ("off", |s| s.off)];
        for (what, f) in by {
            of.sort_by(|a, b| f(&b.2).total_cmp(&f(&a.2)));
            for d in of.iter().take(3) {
                println!("  most {what}: {} nudge {:?}: {}", streams[d.0].0, d.1, brief(&d.2));
            }
        }
    }
    let mut each: std::collections::BTreeMap<(String, bool), Vec<&Seen>> = Default::default();
    for d in &done {
        let name = streams[d.0].0.split('-').next().unwrap().to_string();
        each.entry((name, d.1.is_some())).or_default().push(&d.2);
    }
    for ((name, nudged), v) in each {
        let mut ages: Vec<f32> = v.iter().flat_map(|s| s.ages.iter().copied()).collect();
        println!("  {name} {}: runs {} ticks {} held {} chain {} {} over margin {:.3} s off {:.3}", if nudged { "nudged" } else { "alone" }, v.len(), v.iter().map(|s| s.ticks).sum::<u32>(), v.iter().map(|s| s.held).sum::<u32>(),
            v.iter().map(|s| s.lone).sum::<u32>(), shares(&mut ages), v.iter().map(|s| s.over).fold(0.0, f64::max), v.iter().map(|s| s.off).fold(0.0, f64::max));
    }
}

fn main() {
    let a: Vec<String> = std::env::args().skip(1).collect();
    let doc = doc();
    let rig = rig(&doc);
    match a[0].as_str() {
        "evo" => evo(rig, &a[1..]),
        "known" => known(rig, a.len() > 1),
        "line" => line(rig, a[1].parse().unwrap()),
        "delay" => delay(rig, &doc, a[1].parse().unwrap(), &a[2..]),
        "show" => {
            // show FILE: a line GENE HOW g...
            let text = std::fs::read_to_string(&a[1]).unwrap();
            for ln in text.lines().filter(|l| l.trim_start().starts_with("GENE")) {
                let w: Vec<&str> = ln.split_whitespace().collect();
                let g: Vec<f64> = w[2..].iter().map(|v| v.parse().unwrap()).collect();
                let s = run(rig, &g.try_into().unwrap(), how_of(w[1]), a.len() > 2);
                println!("show: {}", brief(&s));
            }
        }
        _ => panic!("?"),
    }
}
