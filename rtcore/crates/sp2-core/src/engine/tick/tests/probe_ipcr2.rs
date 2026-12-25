#[cfg(test)]
use super::super::*;
use super::common::*;

/// RETELL=n: what the host did before the change: the zeros sent again every n ticks.
fn retell() -> usize {
    std::env::var("RETELL")
        .ok()
        .and_then(|s| s.parse().ok())
        .unwrap_or(0)
}

struct Rig {
    eng: ControlEngine,
    ik: CrankIK,
    t: f64,
    seq: u16,
    q: [f64; LEGS],
    n: usize,
    cal: Option<[f64; LEGS]>,
    hist: Vec<[f64; LEGS]>,
    trip: Option<String>,
}

impl Rig {
    fn new(start: [f64; 6]) -> Self {
        let ik = symmetric_ik();
        let mut eng = ControlEngine::new(symmetric_ik(), None, 800.0, 20_000);
        let q0 = ik.solve(&start, None, None).unwrap();
        let (t, seq, q) = bring_on(&mut eng, q0);
        Self {
            eng,
            ik,
            t,
            seq,
            q,
            n: 0,
            cal: None,
            hist: vec![],
            trip: None,
        }
    }
    fn tell(&mut self, cal: [f64; LEGS]) {
        self.cal = Some(cal);
        assert!(self.eng.apply_cmd(EngineCmd::SetCalZero(Some(cal))));
    }
    fn step(&mut self) {
        let r = retell();
        if r > 0 && self.n % r == 0 && self.cal.is_some() {
            self.eng.apply_cmd(EngineCmd::SetCalZero(self.cal));
        }
        self.n += 1;
        let out = tick(
            &mut self.eng,
            &mut self.t,
            &mut self.seq,
            BoardState::On,
            self.q,
        );
        if let Some(why) = out.tripped {
            self.trip.get_or_insert(format!("{why:?} at tick {}", self.n));
        }
        if let Some(q) = out.send_q {
            self.q = q;
        }
        self.hist.push(self.q);
    }
    /// how far the real cranks (sent + the zeros) are from those of `pose`, deg, the worst leg
    fn off(&self, pose: &[f64; 6]) -> f64 {
        let Ok(q) = self.ik.solve(pose, Some(&self.q), None) else {
            return f64::NAN;
        };
        let c = self.cal.unwrap_or([0.0; LEGS]);
        (0..LEGS)
            .map(|i| (self.q[i] + c[i] - q[i]).abs())
            .fold(0.0, f64::max)
            .to_degrees()
    }
    fn say(&self, what: &str, pose: &[f64; 6]) {
        println!(
            "  {what}: mode {:?} z {:.3} real cranks off by {:.3} deg, trim {}, frozen {}, drops {}, max accel {:.0} deg/s2, trip {:?}",
            self.eng.mode.kind(),
            self.eng.setpoint[2],
            self.off(pose),
            self.eng
                .trim
                .cur
                .map_or("none".to_string(), |c| format!("{:.3}", c[0].to_degrees())),
            self.eng.trim.frozen,
            self.eng.trim.dropped,
            if self.hist.len() > 2 {
                max_accel_deg(&self.hist)
            } else {
                0.0
            },
            self.trip
        );
    }
    fn follow(&mut self, pose: impl Fn(usize) -> [f64; 6], ticks: usize) -> usize {
        let mut refused = 0;
        for k in 0..ticks {
            if k % 8 == 0
                && !self.eng.apply_cmd(EngineCmd::SetPoseTarget {
                    pose: pose(k),
                    expires_at: self.t + 0.15,
                })
            {
                refused += 1;
            }
            self.step();
        }
        refused
    }
    fn go(&mut self, id: u64, a: [f64; 6], b: [f64; 6], secs: f64) -> bool {
        let n = (secs / DT) as usize;
        let poses: Vec<[f64; LEGS]> = (0..=n)
            .map(|k| {
                let s = k as f64 / n as f64;
                let s = s * s * s * (10.0 - 15.0 * s + 6.0 * s * s);
                core::array::from_fn(|i| a[i] + (b[i] - a[i]) * s)
            })
            .collect();
        assert!(self.eng.traj.load(
            id,
            DT,
            &poses,
            &crate::engine::spline_curvature(&poses)
        ));
        let ok = self
            .eng
            .apply_cmd(EngineCmd::StartTrajectory { start_t: self.t });
        for _ in 0..n + 80 {
            self.step();
        }
        ok
    }
}

fn at(z: f64) -> [f64; 6] {
    [0.0, 0.0, z, 0.0, 0.0, 0.0]
}

/// `below` mm under the edge, and zeros that put its cranks past the edge by `past` of the way there
fn place(below: f64, past: f64) -> ([f64; 6], [f64; LEGS]) {
    let ik = symmetric_ik();
    let edge = z_edge(&ik);
    let qe = ik.solve(&at(edge), None, None).unwrap();
    let qh = ik.solve(&at(edge - below), None, None).unwrap();
    (
        at(edge - below),
        core::array::from_fn(|i| past * (qe[i] - qh[i])),
    )
}

#[test]
fn probe_ipcr2() {
    for (below, past) in [(5.0, 1.5), (0.5, 1.5), (0.05, 1.5)] {
        let (high, cal) = place(below, past);
        println!(
            "== start {below} mm under the edge, zeros {:.3} deg, retell {}",
            cal[0].to_degrees(),
            retell()
        );
        println!(" P1 zeros told while on, a Go away at once, then a second Go");
        let mut r = Rig::new(high);
        r.tell(cal);
        let ok = r.go(1, high, at(0.0), 6.0);
        r.say(&format!("after Go 1 (taken {ok})"), &at(0.0));
        for _ in 0..2400 {
            r.step();
        }
        r.say("3 s held", &at(0.0));
        let ok = r.go(2, at(0.0), at(10.0), 6.0);
        r.say(&format!("after Go 2 (taken {ok})"), &at(10.0));

        println!(" P2 a stream from there to zero");
        let mut r = Rig::new(high);
        r.tell(cal);
        let mut refused = r.follow(|_| high, 40);
        let d0 = r.eng.trim.dropped;
        let mut left = None;
        for k in 0..100 {
            refused += r.follow(|_| at(0.0), 80);
            if left.is_none() && r.eng.setpoint[2].abs() < 1.0 {
                left = Some((k + 1) as f64 * 0.1);
            }
        }
        r.say(
            &format!("10 s (drops while held there {d0}, arrived after {left:?} s, refused {refused})"),
            &at(0.0),
        );

        println!(" P3 a stream that stays there 5 s, then small moves there 5 s");
        let mut r = Rig::new(high);
        r.tell(cal);
        r.follow(|_| high, 4000);
        let h = &r.hist[400..];
        let pp = (0..LEGS)
            .map(|i| {
                let v = h.iter().map(|q| q[i]);
                v.clone().fold(f64::MIN, f64::max) - v.fold(f64::MAX, f64::min)
            })
            .fold(0.0, f64::max)
            .to_degrees();
        r.say(&format!("still (cranks move {pp:.4} deg peak to peak)"), &high);
        let hz = high[2];
        let refused = r.follow(
            |k| {
                let w = core::f64::consts::TAU * 0.5 * k as f64 * DT;
                [5.0 * w.sin(), 0.0, hz - 3.0 * (1.0 - w.cos()), 0.0, 0.0, 0.0]
            },
            4000,
        );
        r.say(&format!("small moves (refused {refused})"), &high);

        println!(" P5 a hold there, the zeros corrected during it");
        let mut r = Rig::new(high);
        r.tell(cal);
        for _ in 0..800 {
            r.step();
        }
        r.say("held 1 s", &high);
        let good: [f64; LEGS] = core::array::from_fn(|i| -0.2 * cal[i]);
        r.tell(good);
        for _ in 0..4000 {
            r.step();
        }
        r.say("corrected zeros, held 5 s", &high);
        r.follow(|_| high, 4000);
        r.say("then streamed 5 s", &high);
    }
}
