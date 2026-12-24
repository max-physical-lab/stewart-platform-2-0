// trans FAMILY FROM COUNT [trace]: every way into, through and out of the cone's state (lean into leave drop hop frames), or `old:FAMILY` of common.rs.
// One line a seed goes to $OUT/seeds.txt, so two builds can be compared seed by seed.
#![allow(dead_code)]
include!("../common.rs");
use std::io::Write;

#[derive(Default, Clone)]
struct Rec {
    seed: u64, what: String, trip: Option<String>, trip_at: String, short: u64, unver: u64, exits: u64, viol: u64, peak: f64, mode: String,
    far: f64, stop_ms: f64, stop_v: f64, stop_up: f64, held: bool, reach: f64, age: f64, vmax: f64, over_quiet: bool, ticks: u64, clean_exits: u64, late: f64,
}
/// What the host asks: a law in the cone (bounded rate and acceleration), jumps in it, or six free axes.
struct Src { rig: Rig, x: P2, v: P2, a: P2, next: f64, kind: usize, hold: f64, ph: P, fr: P, vcap: f64, room: f64 }
impl Src {
    fn new(rig: Rig, r: &mut Rng, kind: usize) -> Self {
        Self { rig, x: (0.0, 0.0), v: (0.0, 0.0), a: (0.0, 0.0), next: 0.0, kind, hold: 0.02 * 15f64.powf(r.n()), ph: std::array::from_fn(|_| r.n()), fr: std::array::from_fn(|_| r.r(0.3, 1.8)), vcap: r.r(30.0, 68.0), room: r.r(0.2, 1.0) }
    }
    fn from(mut self, p: &P) -> Self { self.x = (p[3], p[4]); self.clip(); self }
    fn clip(&mut self) {
        for _ in 0..8 { let l = (self.x.0.to_radians().cos() * self.x.1.to_radians().cos()).acos().to_degrees();
            if l > self.rig.cap { let k = self.rig.cap / l * (1.0 - 1e-12); self.x = (self.x.0 * k, self.x.1 * k); } }
    }
    fn at(&mut self, t: f64, r: &mut Rng) -> P {
        let h = 1.0 / 120.0;
        match self.kind {
            0 => {
                if t >= self.next { self.next = t + r.r(0.02, 0.25); let a = r.n() * TAU; self.a = (1500.0 * a.cos(), 1500.0 * a.sin()); if r.n() < 0.3 { self.a = (0.0, 0.0); } }
                self.v.0 += self.a.0 * h; self.v.1 += self.a.1 * h;
                let n = self.v.0.hypot(self.v.1); if n > self.vcap { self.v.0 *= self.vcap / n; self.v.1 *= self.vcap / n; }
                self.x.0 += self.v.0 * h; self.x.1 += self.v.1 * h; self.clip();
                self.rig.tilted(self.x.0, self.x.1)
            }
            1 => {
                if t >= self.next { self.next = t + self.hold; let (l, a) = (self.rig.cap * if r.n() < 0.5 { 1.0 } else { r.n().sqrt() }, r.n() * TAU); self.x = (l * a.cos(), l * a.sin()); self.clip(); }
                self.rig.tilted(self.x.0, self.x.1)
            }
            _ => {
                let lv = self.rig.tilted(0.0, 0.0); let rm = [25.0, 25.0, 12.0, 9.0, 9.0, 9.0];
                std::array::from_fn(|i| lv[i] + self.room * rm[i] * (TAU * (self.fr[i] * t + self.ph[i])).sin())
            }
        }
    }
}
#[derive(Clone, Copy, PartialEq, Debug)]
enum In { On, Off, Fault, NoStatus, LinkDown, Estop, LinkNan }
struct W { b: Bench, r: Rng, gaps: Gaps, rec: Rec, expect: bool, region: Option<TiltRegion>, on: Rig, trace: bool, lastv: f64, t0: f64 }
impl W {
    fn t(&self) -> f64 { self.b.t - self.t0 }
    /// One tick, of any input the loop can hand the engine.
    fn tick(&mut self, dt: f64, how: In) {
        let b = &mut self.b;
        b.t = tag_time(b.t + dt);
        let state = match how { In::Off => BoardState::Off, In::Fault => BoardState::Fault, _ => BoardState::On };
        let st = status(b.seq, state, b.t, b.q);
        let link_t = if how == In::LinkNan { f64::NAN } else { b.t };
        let (c0, u0, e0) = (self.rec.short, self.rec.unver, self.rec.exits);
        let out = b.eng.step(TickInput { t: b.t, link_t, link_up: how != In::LinkDown, status: if matches!(how, In::NoStatus | In::LinkDown) { None } else { Some(st) }, emergency_stop: how == In::Estop });
        b.seq = b.seq.wrapping_add(1);
        self.rec.ticks += 1;
        let was = b.prev_sent;
        if let Some(t) = out.tripped && self.rec.trip.is_none() {
            self.rec.trip = Some(format!("engine: {t}"));
            self.rec.trip_at = format!("t {:.4} dt {dt:.5} mode {:?} v before {:.1} short+{} unver+{} exits+{}", b.t - self.t0, out.mode_kind, self.lastv, out.crank_shortfalls - c0, out.crank_unverified - u0, out.tube_exits - e0);
        }
        let mut v = 0.0;
        if let Some(sent) = out.send_q {
            if let Some(p) = was { v = sent.iter().zip(&p).map(|(a, b)| (a - b).abs().to_degrees() / dt).fold(0.0, f64::max); self.rec.vmax = self.rec.vmax.max(v); }
            b.prev_sent = Some(sent);
            let f = sent.map(|v| f64::from(v as f32));
            let _ = b.g.push(b.t, &f);
            if let Some(a) = b.g.last_a { let m = a.iter().fold(0.0, |m: f64, v| m.max(*v)); if m > self.rec.peak { self.rec.peak = m; self.rec.mode = format!("{:?} t {:.4} dt {dt:.5}", out.mode_kind, b.t - self.t0); }
                if m > A_G * 1.0005 && out.crank_shortfalls == c0 && out.crank_unverified == u0 { self.rec.over_quiet = true; } }
            if b.j.frame(b.t, &sent) == 2 && self.rec.trip.is_none() { self.rec.trip = Some(format!("board: {}", b.j.why())); self.rec.trip_at = format!("t {:.4} dt {dt:.5} mode {:?}", b.t - self.t0, out.mode_kind); }
            b.q = sent;
        } else { b.prev_sent = None; b.g.reset(); let q = b.q; b.j.enable(&q); }
        (self.rec.short, self.rec.unver, self.rec.exits, self.rec.viol) = (out.crank_shortfalls, out.crank_unverified, out.tube_exits, out.spacing_violations);
        if self.expect { self.rec.clean_exits += out.tube_exits - e0; let d = self.on.region().dist(&b.tube.coords(&b.eng.setpoint)); if d > self.rec.far { self.rec.far = d; } }
        if self.trace { println!("{:.5} {dt:.5} {how:?} {:?} x {:?} v {v:.1} a {:.0} short {} unv {} exits {} age {:.4} trip {:?}", b.t - self.t0, out.mode_kind, b.eng.setpoint.map(|v| (v * 1e3).round() / 1e3), b.g.last_a.map_or(0.0, |a| a.iter().fold(0.0f64, |m, v| m.max(*v))), out.crank_shortfalls, out.crank_unverified, out.tube_exits, out.aim_age_s, out.tripped); }
        self.lastv = v;
        b.out = Some(out);
    }
    fn say(&mut self, rig: Option<Rig>) { self.expect = false; self.region = rig.map(|x| x.region()); if let Some(x) = rig { self.on = x; self.b.tube.enter(&ZERO_POSE, Some(x.region())); } let g = self.region; self.b.say(g); if self.trace { println!("  say {:?}", rig.map(|x| x.cap)); } }
    fn send(&mut self, p: P) -> bool { if self.b.rig.ik.solve(&p, None, None).is_err() { return false; } let ok = self.b.send(p); if self.trace { println!("  target {:?} off {:.4} taken {ok}", p.map(|v| (v * 1e3).round() / 1e3), self.on.region().dist(&self.b.tube.coords(&p))); } ok }
    fn dead(&self) -> bool { self.rec.trip.is_some() }
    fn calm(&mut self) { if self.region.is_some() && self.on.region().dist(&self.b.tube.coords(&self.b.eng.setpoint)) < 1e-3 { self.expect = true; } }
    /// `src` for `lasts` seconds at 120 Hz, `shape` over it (stream time since the start, the target), a tick at every spacing of the seed's kind.
    fn play(&mut self, src: &mut Src, lasts: f64, trims: bool, mut shape: impl FnMut(f64, P, &mut Rng) -> Option<P>) {
        let from = self.t(); let mut sent = -1.0; let mut next_trim = from + self.r.r(0.0, 0.4);
        while self.t() - from < lasts && !self.dead() {
            let t = self.t() - from;
            if (t * 120.0).floor() > sent { sent = (t * 120.0).floor(); let p = src.at(t, &mut self.r); if let Some(p) = shape(t, p, &mut self.r) { self.send(p); } }
            if trims && self.t() >= next_trim { next_trim = self.t() + self.r.r(0.02, 0.4); let c = self.r.r(0.0, 0.03); let q: P = std::array::from_fn(|_| if self.r.n() < 0.5 { c } else { -c }); self.b.eng.apply_cmd(EngineCmd::SetCalZero(Some(q))); }
            let fast = self.lastv > 45.0; let dt = self.gaps.next(&mut self.r, fast);
            self.tick(dt, In::On);
            if let Some(o) = &self.b.out && o.aim_age_s.is_finite() { self.rec.age = self.rec.age.max(o.aim_age_s); }
        }
    }
    /// A Stop now, and no target after it: how long until it holds, and whether any tick of it goes faster than the one before.
    fn stop(&mut self, cmd: EngineCmd) {
        if self.dead() { return; }
        let v0 = self.lastv; let at = self.t(); let mut was = v0; let expect = self.expect;
        self.b.eng.apply_cmd(cmd); self.expect = expect;
        for _ in 0..400 {
            if matches!(self.b.eng.mode, ControlMode::Hold { .. }) { self.rec.held = true; break; }
            let dt = self.gaps.next(&mut self.r, true); self.tick(dt, In::On);
            if self.dead() { return; }
            self.rec.stop_up = self.rec.stop_up.max(self.lastv - was); was = self.lastv;
        }
        let ms = (self.t() - at) * 1e3; if ms > self.rec.stop_ms { self.rec.stop_ms = ms; self.rec.stop_v = v0; }
    }
    /// The last target is said again until it is reached: how far from it (mm) the plate stands at the end.
    fn settle(&mut self, p: P) {
        if self.dead() { return; }
        let mut sent = -1.0; let from = self.t();
        while self.t() - from < 2.0 && !self.dead() { let t = self.t() - from; if (t * 120.0).floor() > sent { sent = (t * 120.0).floor(); self.send(p); } self.tick(DT, In::On); }
        self.rec.reach = self.rec.reach.max(ball_dist(&p, &self.b.eng.setpoint));
        if let Some(o) = &self.b.out { self.rec.late = o.aim_age_s; }
    }
}
fn trans(fam: &str, seed: u64, rig: Rig, trace: bool) -> Rec {
    let mut r = Rng(seed.wrapping_mul(0xD134_2543_DE82_EF95) ^ 4242);
    let gaps = Gaps::new(&mut r);
    let other = Rig { home: [r.r(-6.0, 6.0), r.r(-6.0, 6.0), 32.5 + r.r(-3.0, 8.0)], pivot: [0.0, 0.0, 94.925 + r.r(-15.0, 15.0)], cap: r.r(8.0, 16.0), ..rig };
    let (l, a) = (rig.cap * 0.9 * r.n(), r.n() * TAU);
    let mut start = rig.tilted(l * a.cos(), l * a.sin());
    let trims = r.n() < 0.4; let kind = usize::from(r.n() < 0.3);
    if fam == "lean" { let m = [6.0, 6.0, 6.0, 3.0, 3.0, 3.0]; let k = if r.n() < 0.3 { 0.1 } else { 1.0 }; for i in 0..6 { start[i] += k * m[i] * r.r(-1.0, 1.0); } }
    if rig.ik.solve(&start, None, None).is_err() { start = rig.tilted(0.0, 0.0); }
    let b = Bench::at(rig, &start); let t0 = b.t;
    let mut w = W { b, gaps, rec: Rec { seed, ..Rec::default() }, expect: false, region: None, on: rig, trace, lastv: 0.0, t0, r };
    w.rec.what = format!("seed {seed} gaps {} kind {kind} trims {trims}", w.gaps.kind);
    w.say(Some(rig));
    let mut src = Src::new(rig, &mut w.r, kind).from(&start);
    let mut end = rig; let mut end_said = true;
    match fam {
        // balance started on a leaned or shifted plate: at once, or by a way of its own
        "lean" => { let way = if w.r.n() < 0.4 { 0.0 } else { w.r.r(0.05, 0.6) }; w.rec.what += &format!(" way {way:.2}");
            w.play(&mut src, 1.2, trims, |t, p, _| { let s = if way > 0.0 { (t / way).min(1.0) } else { 1.0 }; let s = s * s * (3.0 - 2.0 * s); Some(std::array::from_fn(|i| start[i] + s * (p[i] - start[i]))) });
            w.calm(); w.play(&mut src, 0.8, trims, |_, p, _| Some(p)); }
        // one stream's brake runs into the next stream: of the same cone, another, or none
        "into" => {
            w.calm();
            for _ in 0..3 { let lasts = w.r.r(0.2, 0.7); w.play(&mut src, lasts, trims, |_, p, _| Some(p)); if w.dead() { break; }
                let (how, gap, next) = (w.r.k(4), w.r.r(0.0, 0.06), w.r.k(3));
                match how { 0 => { w.b.eng.apply_cmd(EngineCmd::Stop); } 1 => { w.b.eng.apply_cmd(EngineCmd::Hold); } 2 => { let f = w.t(); while w.t() - f < 0.1 && !w.dead() { let dt = w.gaps.next(&mut w.r, false); w.tick(dt, In::On); } } _ => {} }
                let f = w.t(); if how < 3 { while w.t() - f < gap && !w.dead() { let dt = w.gaps.next(&mut w.r, false); w.tick(dt, In::On); } }
                w.rec.what += &format!(" [{how} {:.0}ms {next}]", gap * 1e3);
                let same = next == 0; let was = w.expect;
                let to = match next { 0 => Some(end), 1 => { end = if end.cap == rig.cap { other } else { rig }; Some(end) } _ => None };
                if !(same && how == 2 && w.r.n() < 0.5) { w.say(to); end_said = to.is_some(); if same { w.expect = was && how != 3; } }
                src = Src::new(end, &mut w.r, if to.is_none() { 2 } else { kind }).from(&w.b.eng.setpoint);
                if to.is_none() { let ph = w.b.eng.setpoint; src.room = 0.3; let lasts = w.r.r(0.1, 0.5); let first = src.at(0.0, &mut Rng(1)); w.play(&mut src, lasts, trims, |_, p, _| Some(std::array::from_fn(|i| ph[i] + p[i] - first[i]))); let d = w.r.k(2); if d == 0 { w.b.eng.apply_cmd(EngineCmd::Hold); } w.say(Some(end)); end_said = true; src = Src::new(end, &mut w.r, kind).from(&w.b.eng.setpoint); }
            }
            w.play(&mut src, 0.8, trims, |_, p, _| Some(p)); }
        // targets that go off the cone at the law's pace, and come back: the ball search's 6 mm, a jump, a heave, a yaw
        "leave" => { let axis = w.r.k(4); let d = [6.0, 6.0, 5.0, 3.0][axis] * w.r.r(0.05, 1.5) * if w.r.n() < 0.5 { 1.0 } else { -1.0 }; let ax = [0, 1, 2, 5][axis]; let (at, long, jump) = (w.r.r(0.1, 0.6), w.r.r(0.05, 0.8), w.r.n() < 0.3); w.rec.what += &format!(" axis {ax} by {d:.2} at {at:.2} for {long:.2} jump {jump}");
            w.play(&mut src, 1.6, trims, |t, mut p, _| { let s = ((t - at) / long).clamp(0.0, 1.0); p[ax] += d * if jump { f64::from(s > 0.0 && s < 1.0) } else { 64.0 * (s * (1.0 - s)).powi(3) }; Some(p) });
            w.play(&mut src, 0.5, trims, |_, p, _| Some(p)); w.calm(); w.play(&mut src, 0.4, trims, |_, p, _| Some(p)); }
        // the drives off, a fault, a missed read, the link down, an emergency stop, a stall, a link time that is no number, while it moves
        "drop" => for _ in 0..3 { let lasts = w.r.r(0.15, 0.5); w.play(&mut src, lasts, trims, |_, p, _| Some(p)); if w.dead() { break; }
            let how = w.r.k(8); let n = 1 + w.r.k(40); let keep = w.r.n() < 0.4; w.rec.what += &format!(" [{how} x{n} keep {keep}]");
            for k in 0..n { let dt = w.gaps.next(&mut w.r, false); match how { 0 => w.tick(dt, In::Off), 1 => w.tick(dt, In::Fault), 2 => w.tick(dt, In::NoStatus), 3 => w.tick(dt, In::LinkDown), 4 => w.tick(dt, if k == 0 { In::Estop } else { In::Off }), 5 => { if k == 0 { let d = w.r.r(0.25, 0.5); w.b.g.reset(); let q = w.b.q; w.b.j.enable(&q); w.b.prev_sent = None; w.tick(d, In::On); } else { w.tick(dt, In::On); } } 6 => w.tick(dt, if k == 0 { In::LinkNan } else { In::On }), _ => { w.b.eng.apply_cmd(EngineCmd::Stop); w.tick(dt, In::On); } }
                if keep && k % 7 == 3 { let p = src.at(0.0, &mut Rng(k as u64)); w.send(p); } }
            for _ in 0..3 { w.tick(DT, In::On); }
            if !keep { w.say(Some(rig)); } else { w.expect = false; }
            src = Src::new(rig, &mut w.r, kind).from(&w.b.eng.setpoint); end_said = !keep; if keep { w.rec.what += "k"; } }
        // targets a hair off the cone: on it, past `SAME_MM`, and back, from one to the next
        "hop" => { w.calm(); let much = w.r.r(0.005, 0.05); let z = w.r.n() < 0.5; w.rec.what += &format!(" by {much:.4}"); w.play(&mut src, 2.0, trims, |_, mut p, r| { p[if z { 2 } else { 0 }] += much * r.r(-1.0, 1.0); Some(p) }); }
        // targets that come late, twice, in bursts, or not for a while
        "frames" => { w.calm(); let mut q: Vec<(f64, P)> = vec![]; let (late, lose) = (w.r.r(0.0, 0.12), w.r.r(0.0, 0.3)); let mut last = None; w.rec.what += &format!(" late {late:.3} lose {lose:.2}");
            w.play(&mut src, 2.0, trims, |t, p, r| { if r.n() >= lose { let at = t + late * r.n().powi(3); let at = q.last().map_or(at, |x| x.0.max(at)); q.push((at, p)); } let n = q.partition_point(|x| x.0 <= t); let got = if n > 0 { q.drain(..n).next_back().map(|x| x.1) } else { None }; if got.is_some() { last = got; } got.or(if r.n() < 0.3 { last } else { None }) }); }
        _ => panic!(),
    }
    // the end: a Stop, a Hold, or silence in motion; then the same machine goes on
    if w.r.n() < 0.7 { let c = if w.r.n() < 0.7 { EngineCmd::Stop } else { EngineCmd::Hold }; w.stop(c); w.expect = false; w.say(Some(end)); } else if !end_said { w.expect = false; w.say(Some(end)); }
    let mut last = Src::new(end, &mut w.r, 1); let p = last.at(0.0, &mut w.r); w.settle(p);
    w.stop(EngineCmd::Stop);
    w.rec.clone()
}
fn main() {
    let a: Vec<String> = std::env::args().collect();
    let (rig, _doc) = rig();
    let (fam, from, n): (&str, u64, u64) = (&a[1], a[2].parse().unwrap(), a[3].parse().unwrap());
    if a.len() > 4 { let e = trans(fam, from, rig, true); println!("{} {:?} {}", e.what, e.trip, e.trip_at); return; }
    let one = |k: u64| -> Rec { if let Some(f) = fam.strip_prefix("old:") { let e = run(f, k, rig, false);
        Rec { seed: k, trip_at: format!("stood {} {}", e.stood, e.mode), what: e.what, trip: e.trip, short: e.short, unver: e.unver, exits: e.exits, viol: e.viol, peak: e.peak, far: e.far, vmax: e.vmax, ticks: e.ticks, held: true, ..Rec::default() } } else { trans(fam, k, rig, false) } };
    let next = std::sync::atomic::AtomicU64::new(from);
    let mut all: Vec<Rec> = std::thread::scope(|s| { let hs: Vec<_> = (0..4).map(|_| s.spawn(|| { let mut v = vec![]; loop { let k = next.fetch_add(1, std::sync::atomic::Ordering::Relaxed); if k >= from + n { break v; } v.push(one(k)); } })).collect(); hs.into_iter().flat_map(|h| h.join().unwrap()).collect() });
    all.sort_by_key(|e| e.seed);
    if let Ok(o) = std::env::var("OUT") { let mut f = std::fs::File::create(format!("{o}/seeds.txt")).unwrap(); for e in &all { writeln!(f, "{} trip {} short {} unver {} exits {} clean {} peak {:.0} far {:.3} stop {:.1} up {:.1} reach {:.4} age {:.4} v {:.0} | {} | {} | {}", e.seed, u8::from(e.trip.is_some()), e.short, e.unver, e.exits, e.clean_exits, e.peak, e.far, e.stop_ms, e.stop_up, e.reach, e.age, e.vmax, e.what, e.trip.clone().unwrap_or_default(), e.trip_at).unwrap(); } }
    let c = |f: &dyn Fn(&Rec) -> bool| all.iter().filter(|e| f(e)).count();
    println!("== {fam} {from}+{n}: ticks {} tripped {} short {} unver {} exits {} exits-with-targets-in-cone {} over A_G unsaid {} viol {} not held {} reach>0.01 {} far>0.75 {}", all.iter().map(|e| e.ticks).sum::<u64>(), c(&|e| e.trip.is_some()), c(&|e| e.short > 0), c(&|e| e.unver > 0), c(&|e| e.exits > 0), c(&|e| e.clean_exits > 0), c(&|e| e.over_quiet), c(&|e| e.viol > 0), c(&|e| e.trip.is_none() && !e.held), c(&|e| e.trip.is_none() && e.reach > 0.01), c(&|e| e.far > 0.7501));
    let mut trips: BTreeMap<String, (u32, String)> = BTreeMap::new();
    for e in &all { if let Some(t) = &e.trip { let key: String = t.chars().filter(|c| !c.is_ascii_digit()).take(60).collect(); let x = trips.entry(key).or_insert((0, format!("{} :: {t} :: {}", e.what, e.trip_at))); x.0 += 1; } }
    for (k, (c, eg)) in trips { println!("  TRIP {c} x {k} :: {eg}"); }
    let top = |name: &str, key: &dyn Fn(&Rec) -> f64| { let mut w: Vec<_> = all.iter().filter(|e| e.trip.is_none()).collect(); w.sort_by(|a, b| key(b).total_cmp(&key(a))); let mid = w.get(w.len() / 2).map_or(0.0, |e| key(e)); println!("  {name} median {mid:.4}"); for e in w.iter().take(4) { println!("    {:.4} | {} | {} | short {} unver {} exits {} stop from {:.0} deg/s", key(e), e.what, e.mode, e.short, e.unver, e.exits, e.stop_v); } };
    top("peak", &|e| e.peak); top("far", &|e| e.far); top("stop ms", &|e| e.stop_ms); top("faster after Stop deg/s", &|e| e.stop_up); top("reach mm", &|e| e.reach); top("aim age s", &|e| e.age); top("short", &|e| e.short as f64); top("unver", &|e| e.unver as f64); top("exits while in cone", &|e| e.clean_exits as f64); top("age at the end", &|e| e.late);
}
