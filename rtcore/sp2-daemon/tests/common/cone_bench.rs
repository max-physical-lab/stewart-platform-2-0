//! The bench of the tests on a balance's certified cone: the engine with the drives on, two REAL balance streams and the rig they ran on, the spacings the
//! board can show, and what the board may read on any of them.
#![allow(clippy::unwrap_used)]

use rtcore::AXES;
use rtcore::engine::{ControlEngine, EngineCmd, TickInput, TickOutput};
use rtcore::machine::stewart::TiltRegion;
use rtcore::machine::stewart::kin::rot::rpy_matrix;
use rtcore::machine::stewart::kin::{CrankIK, LegGeom};
use rtcore::machine::stewart::tube::ball_dist;
use rtcore::safety::accel::AccelGuard;
use rtcore::tag_grid::{A_G, V_G, filter_spacing_window};
use rtcore::wire::BoardState;

use super::make_status;

pub type P = [f64; AXES];
pub const DT: f64 = 1.0 / 800.0;
/// The host's stream rate.
pub const STREAM_HZ: f64 = 120.0;

/// Two REAL balance streams and the rig they ran on (`rtcore/testdata/balance_stream.json`).
pub struct Tape {
    pub ik: CrankIK,
    home: [f64; 3],
    pivot: [f64; 3],
    pub cap_deg: f64,
    doc: serde_json::Value,
}

fn vec3(v: &serde_json::Value) -> [f64; 3] {
    std::array::from_fn(|i| v[i].as_f64().unwrap())
}

impl Tape {
    pub fn load() -> Self {
        let doc: serde_json::Value = serde_json::from_str(include_str!(concat!(
            env!("RTCORE_REPO"),
            "/rtcore/testdata/balance_stream.json"
        )))
        .unwrap();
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
        Self {
            ik: CrankIK::new(vec3(&doc["center"]), legs),
            home: vec3(&doc["home"]),
            pivot: vec3(&doc["pivot"]),
            cap_deg: doc["cap_deg"].as_f64().unwrap(),
            doc,
        }
    }

    /// The plate tilted by (roll, pitch) about the ball's pivot, as `kin/tilt.py` `about` places it.
    pub fn tilted(&self, roll: f64, pitch: f64) -> P {
        let (r, c) = (rpy_matrix(roll, pitch, 0.0), self.pivot);
        let at = |i: usize| {
            self.home[i] + c[i] - (r[3 * i] * c[0] + r[3 * i + 1] * c[1] + r[3 * i + 2] * c[2])
        };
        [at(0), at(1), at(2), roll, pitch, 0.0]
    }

    /// The plate leaning `lean` deg, whichever way: `turn` of a whole turn round.
    pub fn leaned(&self, lean: f64, turn: f64) -> P {
        let (s, c) = (turn * std::f64::consts::TAU).sin_cos();
        // (the lean along a ray of (roll, pitch) is linear but for a third-order term)
        let is = ((lean * c).to_radians().cos() * (lean * s).to_radians().cos()).acos();
        let k = lean / is.to_degrees().max(1e-9);
        self.tilted(k * lean * c, k * lean * s)
    }

    pub fn region(&self) -> TiltRegion {
        TiltRegion::new(self.home, self.pivot, self.cap_deg).unwrap()
    }

    /// How far (ball metric, mm) `x` stands from the cone's pose of the same tilt; a tilt past the cap is no pose of the cone.
    pub fn off_cone(&self, x: &P) -> f64 {
        let lean = (x[3].to_radians().cos() * x[4].to_radians().cos()).acos();
        if lean.to_degrees() > self.cap_deg {
            return f64::INFINITY;
        }
        ball_dist(x, &self.tilted(x[3], x[4]))
    }

    /// The stream of `name`: each target's time (s) and pose.
    pub fn stream(&self, name: &str) -> Vec<(f64, P)> {
        let row = |r: &serde_json::Value| {
            let [t, roll, pitch] = vec3(r);
            (t, self.tilted(roll, pitch))
        };
        self.doc[name].as_array().unwrap().iter().map(row).collect()
    }
}

/// The engine with the drives on and the plate standing at `pose`, and what drives it on.
pub struct Bench {
    pub eng: ControlEngine,
    pub t: f64,
    seq: u16,
    q: P,
    /// The oldest command the plate followed, s.
    pub oldest: f64,
    guard: AccelGuard,
    /// The highest the board has read of the cranks sent (deg/s^2).
    pub peak: f64,
    /// The furthest one frame has turned a crank (deg).
    stride: f64,
}

impl Bench {
    pub fn at(ik: CrankIK, pose: &P) -> Self {
        let q = ik.solve(pose, None, None).unwrap();
        let eng = ControlEngine::new(ik, None, 800.0, 64);
        let mut b = Self {
            eng,
            t: 0.0,
            seq: 0,
            q,
            oldest: 0.0,
            guard: AccelGuard::new(),
            peak: 0.0,
            stride: 0.0,
        };
        for state in [
            BoardState::Off,
            BoardState::Off,
            BoardState::On,
            BoardState::On,
        ] {
            b.tick(state);
        }
        assert!(
            ball_dist(&b.eng.setpoint, pose) < 1e-3,
            "the plate stands at {:?}",
            b.eng.setpoint
        );
        b
    }

    pub fn tick(&mut self, state: BoardState) -> TickOutput {
        self.tick_after(DT, state)
    }

    pub fn tick_after(&mut self, dt: f64, state: BoardState) -> TickOutput {
        let out = self.tick_with(dt, state, |_| ());
        assert!(out.tripped.is_none(), "tripped: {:?}", out.tripped);
        out
    }

    /// One tick whose input `change` alters before the engine sees it.
    pub fn tick_with(
        &mut self,
        dt: f64,
        state: BoardState,
        change: fn(&mut TickInput),
    ) -> TickOutput {
        self.t += dt;
        let mut input = TickInput {
            t: self.t,
            link_t: self.t,
            link_up: true,
            status: Some(make_status(self.seq, state, self.t, self.q)),
            emergency_stop: false,
        };
        change(&mut input);
        let out = self.eng.step(input);
        self.seq = self.seq.wrapping_add(1);
        if let Some(sent) = out.send_q {
            let turned = sent.iter().zip(&self.q).map(|(a, b)| (a - b).abs());
            self.stride = turned.fold(self.stride, |most, d| most.max(d.to_degrees()));
            self.q = sent;
            assert!(self.guard.push(self.t, &sent).is_ok());
            let read = self.guard.last_a.iter().flatten();
            self.peak = read.fold(self.peak, |most, a| most.max(*a));
        }
        self.oldest = self.oldest.max(out.aim_age_s);
        out
    }

    /// The drives are off for 0.2 s, then on again.
    pub fn off_and_on(&mut self) {
        for _ in 0..160 {
            self.tick_with(DT, BoardState::Off, |_| ());
        }
        for _ in 0..4 {
            self.tick_with(DT, BoardState::On, |_| ());
        }
        self.tick(BoardState::On);
    }

    /// Drives `stream` from now on, each target at its own time, and gives the pose commanded on every tick and the last tick's output.
    pub fn play(&mut self, stream: &[(f64, P)]) -> (Vec<(f64, P)>, TickOutput) {
        self.play_at(stream, |_| DT)
    }

    /// `play`, tick `k` at `spacing(k)` (s) after the one before.
    pub fn play_at(
        &mut self,
        stream: &[(f64, P)],
        spacing: impl Fn(usize) -> f64,
    ) -> (Vec<(f64, P)>, TickOutput) {
        let (t0, mut path, mut next, mut out) = (self.t, Vec::new(), 0, None);
        while next < stream.len() {
            let dt = spacing(path.len());
            while next < stream.len() && stream[next].0 <= self.t + dt - t0 {
                self.send(stream[next].1);
                next += 1;
            }
            out = Some(self.tick_after(dt, BoardState::On));
            path.push((self.t - t0, self.eng.setpoint));
        }
        (path, out.unwrap())
    }

    /// The host's word for its next stream, as `resume_motion` brings it.
    pub fn say(&mut self, region: Option<TiltRegion>) {
        assert!(self.eng.apply_cmd(EngineCmd::StreamRegion(region)));
    }

    pub fn send(&mut self, pose: P) {
        assert!(self.eng.apply_cmd(EngineCmd::SetPoseTarget {
            pose,
            expires_at: self.t + 0.1,
        }));
    }
}

/// What the ball metric reads of two equal poses, mm: the angle is an `acos` near 1, good to some 1e-8 rad.
pub const SAME_POSE_MM: f64 = 1e-5;

/// The spacings the board can show (s, tick `k`), and the longest of each: the grid's, the least, the grid's with the greatest every quarter of a
/// second, the least and the greatest in turn, and any between.
pub type Spacing = (&'static str, f64, fn(usize) -> f64);
pub fn spacings() -> [Spacing; 5] {
    fn window() -> (f64, f64) {
        filter_spacing_window(800.0)
    }
    [
        ("the grid's", DT, |_| DT),
        ("the least", window().0, |_| window().0),
        ("the greatest now and then", window().1, |k| {
            if k % 180 == 179 { window().1 } else { DT }
        }),
        ("the least and the greatest", window().1, |k| {
            if k % 2 == 0 { window().0 } else { window().1 }
        }),
        ("any", window().1, |k| {
            window().0 * (window().1 / window().0).powf((k as f64 * 0.618_034).fract())
        }),
    ]
}

/// The board never read more than the budget of the cranks sent, no frame turned a crank further than the cone's speed does in the longest one, and every
/// step was one the crank check proved.
pub fn within_the_budget(what: &str, b: &Bench, out: &TickOutput) {
    assert!(
        b.peak <= A_G * (1.0 + 1e-9),
        "{what}: the board read {:.0} of {A_G:.0} deg/s^2",
        b.peak
    );
    let longest = V_G * filter_spacing_window(800.0).1;
    assert!(
        b.stride <= longest,
        "{what}: a frame turned a crank {:.3} of {longest:.3} deg",
        b.stride
    );
    assert_eq!(
        (out.crank_shortfalls, out.crank_unverified),
        (0, 0),
        "{what}"
    );
}

/// `within_the_budget`, and the tube counts no exit.
pub fn certified_within_the_budget(what: &str, b: &Bench, out: &TickOutput) {
    within_the_budget(what, b, out);
    assert_eq!((out.tube_exits, out.tube_overflow), (0, 0), "{what}");
}
