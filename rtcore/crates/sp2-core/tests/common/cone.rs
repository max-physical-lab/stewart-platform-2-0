//! The tilt cone a balance is certified for, on the rig of two REAL balance streams, and the engine driven through it.
#![allow(clippy::unwrap_used)]

use sp2_core::LEGS;
use sp2_core::engine::tube::ball_dist;
use sp2_core::engine::{ControlEngine, EngineCmd, TickInput, TickOutput, TiltRegion};
use sp2_core::kin::rot::rpy_matrix;
use sp2_core::kin::{CrankIK, LegGeom};
use sp2_core::wire::BoardState;

use super::make_status;

pub type P = [f64; LEGS];
pub const DT: f64 = 1.0 / 800.0;

/// Two REAL balance streams and the rig they ran on (`rtcore/testdata/balance_stream.json`).
pub struct Tape {
    pub ik: CrankIK,
    pub home: [f64; 3],
    pub pivot: [f64; 3],
    pub cap_deg: f64,
    doc: serde_json::Value,
}

pub fn vec3(v: &serde_json::Value) -> [f64; 3] {
    std::array::from_fn(|i| v[i].as_f64().unwrap())
}

impl Tape {
    pub fn load() -> Self {
        let doc: serde_json::Value =
            serde_json::from_str(include_str!("../../../../testdata/balance_stream.json")).unwrap();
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
    pub seq: u16,
    pub q: P,
    /// The oldest command the plate followed, s.
    pub oldest: f64,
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
            self.q = sent;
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
        let (t0, mut path, mut next, mut out) = (self.t, Vec::new(), 0, None);
        while next < stream.len() {
            while next < stream.len() && stream[next].0 <= self.t + DT - t0 {
                self.send(stream[next].1);
                next += 1;
            }
            out = Some(self.tick(BoardState::On));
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
