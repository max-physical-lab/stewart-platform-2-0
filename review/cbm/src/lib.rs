//! The reviewer's own probe of the cone's bound. (cbm.sh appends `cbm_*` readers to the core's sources before this is built.)
use sp2_core::engine::tube::{Tube, ball_dist};
use sp2_core::engine::{ControlEngine, EngineCmd, StatusSnapshot, TickInput, TiltRegion};
use sp2_core::kin::rot::rpy_matrix;
use sp2_core::kin::{CrankIK, LegGeom, ZERO_POSE};
use sp2_core::safety::accel::AccelGuard;
use sp2_core::wire::{BoardState, DriveState, QOK_ALL};

pub type P = [f64; 6];
pub const DT: f64 = 1.0 / 800.0;
pub const DEG: f64 = std::f64::consts::PI / 180.0;

pub struct Rng(pub u64);
impl Rng {
    /// xorshift64*
    pub fn u(&mut self) -> f64 {
        self.0 ^= self.0 >> 12;
        self.0 ^= self.0 << 25;
        self.0 ^= self.0 >> 27;
        (self.0.wrapping_mul(0x2545_F491_4F6C_DD1D) >> 11) as f64 / (1u64 << 53) as f64
    }
    pub fn n(&mut self) -> f64 {
        (-2.0 * (1.0 - self.u()).ln()).sqrt() * (std::f64::consts::TAU * self.u()).cos()
    }
    pub fn k(&mut self, n: usize) -> usize {
        ((self.u() * n as f64) as usize).min(n - 1)
    }
}

fn vec3(v: &serde_json::Value) -> [f64; 3] {
    std::array::from_fn(|i| v[i].as_f64().unwrap())
}

#[derive(Clone, Copy)]
pub struct Rig {
    pub ik: CrankIK,
    pub home: [f64; 3],
    pub pivot: [f64; 3],
    pub cap: f64,
}
pub fn rig() -> Rig {
    let doc: serde_json::Value = serde_json::from_str(include_str!("../../../rtcore/testdata/balance_stream.json")).unwrap();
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
    Rig {
        ik: CrankIK::new(vec3(&doc["center"]), legs),
        home: vec3(&doc["home"]),
        pivot: vec3(&doc["pivot"]),
        cap: doc["cap_deg"].as_f64().unwrap(),
    }
}
pub fn lean(r: f64, p: f64) -> f64 {
    ((r * DEG).cos() * (p * DEG).cos()).acos() / DEG
}
impl Rig {
    /// The plate turned by (roll, pitch, yaw) about the pivot, its home moved by `by`.
    pub fn at(&self, by: [f64; 3], roll: f64, pitch: f64, yaw: f64) -> P {
        let (r, c) = (rpy_matrix(roll, pitch, yaw), self.pivot);
        let at = |i: usize| self.home[i] + by[i] + c[i] - (r[3 * i] * c[0] + r[3 * i + 1] * c[1] + r[3 * i + 2] * c[2]);
        [at(0), at(1), at(2), roll, pitch, yaw]
    }
    /// The plate leaning by exactly `l` deg toward `az` (rad).
    pub fn leaned(&self, l: f64, az: f64) -> P {
        let (s, c) = az.sin_cos();
        let mut k = l;
        for _ in 0..20 {
            let is = lean(k * c, k * s);
            if is > 1e-9 {
                k *= l / is;
            }
        }
        self.at([0.0; 3], k * c, k * s, 0.0)
    }
    pub fn region(&self) -> TiltRegion {
        TiltRegion::new(self.home, self.pivot, self.cap).unwrap()
    }
    pub fn q(&self, x: &P) -> Option<P> {
        let (q, ok) = self.ik.reach(x, None, None);
        (ok.iter().all(|&b| b) && q.iter().all(|v| v.is_finite())).then(|| q.map(|v| v / DEG))
    }
}

unsafe extern "C" {
    fn play_new() -> *mut std::ffi::c_void;
    fn play_free(p: *mut std::ffi::c_void);
    fn play_reset(p: *mut std::ffi::c_void);
    fn play_put(p: *mut std::ffi::c_void, tag: f64, q: *const f64);
    fn play_at(p: *const std::ffi::c_void, now: f64, q: *mut f64);
}
struct Play(*mut std::ffi::c_void);
impl Drop for Play {
    fn drop(&mut self) {
        unsafe { play_free(self.0) }
    }
}

#[derive(Debug, Clone, Default)]
pub struct Seen {
    /// mm off the cone: at the frames, on the filter's own path between them, on the path the board plays out of them
    pub far: f64,
    pub arc: f64,
    pub play: f64,
    /// deg/s^2: the board's reading (f64 angles), and the filter's path at an instant
    pub read: f64,
    pub inst: f64,
    /// deg a frame turned a crank, and the fastest any did on the filter's path (deg/s)
    pub stride: f64,
    /// deg/s^2: what the board would read of the straight stop's next step from a state the filter was in, at the worst spacing that step can have
    pub next: f64,
    pub next_dt: f64,
    pub unver: u64,
    pub short: u64,
    pub cut: u64,
    pub exits: u64,
    pub trip: Option<String>,
    /// the greatest ellipsis of the ball metric from the cone while the filter was not free in it
    pub chained: f64,
    pub ticks: u64,
}

pub struct Bench {
    pub rig: Rig,
    pub eng: ControlEngine,
    pub t: f64,
    pub t0: f64,
    seq: u16,
    q: P,
    guard: AccelGuard,
    tube: Tube,
    play: Play,
    pub s: Seen,
    /// what is looked at between the frames
    pub deep: bool,
    pub trace: bool,
    was: Option<(P, P)>,
    gains: P,
    pub payable: bool,
}
impl Bench {
    pub fn at(rig: Rig, pose: &P) -> Option<Self> {
        let q = rig.ik.solve(pose, None, None).ok()?;
        let mut tube = Tube::new();
        tube.enter(&ZERO_POSE, Some(rig.region()));
        let play = Play(unsafe { play_new() });
        let eng = ControlEngine::new(rig.ik, None, 800.0, 64);
        let mut b = Self { rig, eng, t: 100.0, t0: 0.0, seq: 0, q, guard: AccelGuard::new(), tube, play, s: Seen::default(), deep: true, trace: false, was: None, gains: rig.region().cbm_gains(&rig.ik)?, payable: false };
        for s in [BoardState::Off, BoardState::Off, BoardState::On, BoardState::On] {
            b.tick(DT, s);
        }
        b.t0 = b.t;
        Some(b)
    }
    /// How far coordinates stand from the cone (mm), by a ruler of the probe's own: the lean read off the turn itself, not by the product's `dist`.
    fn off(&self, coords: &P) -> f64 {
        let lean = |r: f64, p: f64| rpy_matrix(r, p, 0.0)[8].clamp(-1.0, 1.0).acos() / DEG;
        let (mut r, mut p) = (coords[3], coords[4]);
        for _ in 0..20 {
            let l = lean(r, p);
            if l <= self.rig.cap {
                break;
            }
            (r, p) = (r * self.rig.cap / l, p * self.rig.cap / l);
        }
        let (a, b) = (rpy_matrix(coords[3], coords[4], coords[5]), rpy_matrix(r, p, 0.0));
        let turned = 2.0 * (a.iter().zip(&b).map(|(x, y)| (x - y).powi(2)).sum::<f64>().sqrt() / 8f64.sqrt()).min(1.0).asin();
        let moved = (0..3).map(|i| (coords[i] - self.rig.home[i]).powi(2)).sum::<f64>().sqrt();
        moved + (150.0 + self.rig.pivot.iter().map(|v| v * v).sum::<f64>().sqrt()) * turned
    }
    pub fn send(&mut self, pose: P) -> bool {
        self.eng.apply_cmd(EngineCmd::SetPoseTarget { pose, expires_at: self.t + 0.1 })
    }
    pub fn say(&mut self, r: Option<TiltRegion>) {
        self.eng.apply_cmd(EngineCmd::StreamRegion(r));
    }
    pub fn tick(&mut self, dt: f64, state: BoardState) {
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
        self.s.ticks += 1;
        if let Some(t) = out.tripped && self.s.trip.is_none() {
            self.s.trip = Some(format!("{t}"));
        }
        let x = self.tube.coords(&self.eng.setpoint);
        let off = self.off(&x);
        let was = self.s.far;
        self.s.far = self.s.far.max(off);
        let (_, v, direct) = self.eng.cbm_filter();
        if !direct {
            self.s.chained = self.s.chained.max(off);
        }
        if let Some(sent) = out.send_q {
            let turned = sent.iter().zip(&self.q).fold(0.0f64, |m, (a, b)| m.max((a - b).abs() / DEG));
            self.s.stride = self.s.stride.max(turned);
            let _ = self.guard.push(self.t, &sent);
            if self.payable && direct && v.iter().any(|v| *v != 0.0) {
                let lasts = (0..6).map(|i| self.gains[i] * v[i].abs()).sum::<f64>() / sp2_core::tag_grid::A_G;
                let now = sent.map(|q| q / DEG);
                for h in [6.24e-4, 1.25e-3, 2.5e-3, 6e-3, 12e-3, 25e-3] {
                    let s: f64 = f64::min(h, lasts);
                    let to: P = std::array::from_fn(|i| x[i] + v[i] * (s - 0.5 * s * s / lasts));
                    let Some(q) = self.rig.q(&self.tube.pose(&to)) else { continue };
                    for leg in 0..6 {
                        let v1 = (now[leg] - self.q[leg] / DEG) / dt;
                        let read = ((q[leg] - now[leg]) / h - v1).abs() / (0.5 * (h + dt.min(0.025)));
                        if read > self.s.next { (self.s.next, self.s.next_dt) = (read, h); }
                    }
                }
            }
            if let Some(a) = self.guard.last_a {
                self.s.read = a.iter().fold(self.s.read, |m, v| m.max(*v));
            }
            if self.deep {
                // the way the board went from the frame before to now
                if self.was.is_some() && dt > 2.5e-3 {
                    for k in 1..=4 {
                        let now = self.t - dt * (1.0 - f64::from(k) / 4.0);
                        let mut q = [0.0; 6];
                        unsafe { play_at(self.play.0, now, q.as_mut_ptr()) };
                        if let Ok(p) = self.rig.ik.forward(&q, &self.eng.setpoint, 1e-9, 30) {
                            self.s.play = self.s.play.max(self.off(&self.tube.coords(&p)));
                        }
                    }
                }
                if let Some((x0, v0)) = self.was {
                    // (how long the straight stop from there would have lasted)
                    let lasts = (0..6).map(|i| self.gains[i] * v0[i].abs()).sum::<f64>() / sp2_core::tag_grid::A_G;
                    let along = |t: f64| -> P { std::array::from_fn(|i| way(x0[i], v0[i], x[i], v[i], dt, lasts, t)) };
                    if dt > 3e-3 {
                        for k in 1..=5 {
                            self.s.arc = self.s.arc.max(self.off(&along(dt * f64::from(k) / 6.0)));
                        }
                    }
                    const H: f64 = 1.2e-4;
                    for f in [0.0, 0.5, 1.0] {
                        let t = H + f * (dt - 2.0 * H);
                        let at = |t: f64| self.rig.q(&self.tube.pose(&along(t)));
                        if let (Some(a), Some(b), Some(c)) = (at(t - H), at(t), at(t + H)) {
                            for leg in 0..6 {
                                self.s.inst = self.s.inst.max((a[leg] - 2.0 * b[leg] + c[leg]).abs() / (H * H));
                            }
                        }
                    }
                }
                unsafe { play_put(self.play.0, self.t, sent.as_ptr()) };
            }
            self.q = sent;
            self.was = Some((x, v));
        } else {
            self.guard.reset();
            self.was = None;
            unsafe { play_reset(self.play.0) };
        }
        (self.s.short, self.s.unver, self.s.cut, self.s.exits) = (out.crank_shortfalls, out.crank_unverified, out.crank_budget_out, out.tube_exits);
        if self.trace {
            println!(
                "t {:.6} dt {:.6} roll {:.4} pitch {:.4} v {:.2} {:.2} off {off:.4} far {:.4} arc {:.4} play {:.4} read {:.0} inst {:.0} direct {direct} unver {} short {} cut {} exits {}{}",
                self.t - self.t0, dt, x[3], x[4], v[3], v[4], self.s.far, self.s.arc, self.s.play,
                self.guard.last_a.map_or(0.0, |a| a.iter().fold(0.0f64, |m, v| m.max(*v))), self.s.inst, self.s.unver, self.s.short, self.s.cut, self.s.exits,
                if off > was { " *" } else { "" }
            );
        }
    }
}
/// Where an axis is at `t` of a step of `dt` that took it from (x0, v0) to (x1, v1): at one acceleration, or to a stop inside the step, or by a blend of
/// the straight stop (which lasts `lasts`) and of a step at one acceleration.
fn way(x0: f64, v0: f64, x1: f64, v1: f64, dt: f64, lasts: f64, t: f64) -> f64 {
    let left = x1 - x0 - 0.5 * (v0 + v1) * dt;
    if left.abs() < 1e-9 || v0 == 0.0 {
        return x0 + v0 * t + 0.5 * (v1 - v0) / dt * t * t;
    }
    let stops = |by: f64| { let t = t.min(by); v0 * (t - 0.5 * t * t / by) };
    if v1 == 0.0 {
        return x0 + stops((2.0 * (x1 - x0) / v0).clamp(1e-9, dt));
    }
    let part = (x1 - x0 - 0.5 * v1 * dt - 0.5 * v0 * lasts) / (0.5 * v0 * (dt - lasts));
    if lasts < dt && (0.0..=1.0).contains(&part) {
        let own = (v1 - part * v0) / dt;
        return x0 + (1.0 - part) * stops(lasts) + part * v0 * t + 0.5 * own * t * t;
    }
    // (neither: the cubic through both ends)
    let (u, d) = (t / dt, x1 - x0);
    x0 + v0 * dt * (u - 2.0 * u * u + u * u * u) + v1 * dt * (u * u * u - u * u) + d * (3.0 * u * u - 2.0 * u * u * u)
}
pub fn apart(a: &P, b: &P) -> f64 {
    ball_dist(a, b)
}
