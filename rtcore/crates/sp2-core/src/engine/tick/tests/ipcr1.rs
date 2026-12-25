//! Safety reading of #2035 (not for main): what the sent cranks do while a dropped trim stands frozen. Prints, asserts nothing.
use super::super::*;
use super::common::*;

struct Rig {
    eng: ControlEngine,
    t: f64,
    seq: u16,
    q: [f64; LEGS],
    cal: [f64; LEGS],
    age: f64,
    retell: bool,
    k: u64,
    hist: Vec<[f64; LEGS]>,
    tripped: Option<String>,
}

fn deg(x: f64) -> f64 {
    x.to_degrees()
}
fn far(a: &[f64; LEGS], b: &[f64; LEGS]) -> f64 {
    (0..LEGS)
        .map(|i| deg((a[i] - b[i]).abs()))
        .fold(0.0, f64::max)
}

impl Rig {
    /// One tick; `board` None: the link is down. The base's host tells the zeros again 50 times a second (`RETELL`).
    fn go(&mut self, board: Option<BoardState>) {
        self.k += 1;
        if self.retell && self.k.is_multiple_of(16) {
            assert!(self.eng.apply_cmd(EngineCmd::SetCalZero(Some(self.cal))));
        }
        self.t += DT;
        self.seq = self.seq.wrapping_add(1);
        let st = board.map(|b| {
            let mut s = status(self.seq, b, self.t, self.q);
            s.t_s = [self.t - self.age; LEGS];
            s
        });
        let out = self.eng.step(TickInput {
            t: self.t,
            link_t: self.t,
            link_up: board.is_some(),
            status: st,
            emergency_stop: false,
        });
        if let Some(tr) = out.tripped {
            self.tripped = Some(format!("{tr:?}"));
        }
        if let Some(q) = out.send_q {
            self.q = q;
            self.hist.push(q);
        }
    }
    fn run(&mut self, n: usize, board: Option<BoardState>) {
        for _ in 0..n {
            self.go(board);
        }
    }
    /// Since `from` (cranks): the farthest the sent cranks got, the largest step of one tick, the acceleration.
    fn say(&mut self, what: &str, from: [f64; LEGS]) {
        let mut all = vec![from];
        all.append(&mut self.hist);
        let away = all.iter().map(|q| far(q, &from)).fold(0.0, f64::max);
        let step = all
            .windows(2)
            .map(|w| far(&w[0], &w[1]))
            .fold(0.0, f64::max);
        let cur = self.eng.trim.cur.map(|c| deg(c[0]));
        println!(
            "IPCR1 {what}: away {away:.4} deg, step {step:.5} deg/tick, accel {:.0} deg/s2, trim leg0 {cur:?} of {:.3}, frozen {}, cal {}, dropped {}, lost {}, mode {:?}, trip {:?}",
            max_accel_deg(&all),
            deg(self.cal[0]),
            self.eng.trim.frozen,
            self.eng.trim.cal.is_some(),
            self.eng.trim.dropped,
            self.eng.lost_pose,
            self.eng.mode.kind(),
            self.tripped.take(),
        );
    }
}

fn on_at_z(below: f64, age: f64) -> (Rig, [f64; LEGS]) {
    let ik = symmetric_ik();
    let edge = z_edge(&ik);
    let high = [0.0, 0.0, edge - below, 0.0, 0.0, 0.0];
    let q_edge = ik
        .solve(&[0.0, 0.0, edge, 0.0, 0.0, 0.0], None, None)
        .unwrap();
    let q_high = ik.solve(&high, None, None).unwrap();
    let k = if below > 2.0 { 1.5 } else { 1.1 };
    let cal: [f64; LEGS] = core::array::from_fn(|i| k * (q_edge[i] - q_high[i]));
    let mut eng = ControlEngine::new(ik, None, 800.0, 48_000);
    let (t, seq, q) = bring_on(&mut eng, q_high);
    let r = Rig {
        eng,
        t,
        seq,
        q,
        cal,
        age,
        retell: std::env::var("RETELL").is_ok(),
        k: 0,
        hist: vec![],
        tripped: None,
    };
    (r, high)
}

/// On, at rest `below` mm under the edge, the zeros told and the trim dropped by them.
fn dropped(below: f64, age: f64) -> Rig {
    let (mut r, _) = on_at_z(below, age);
    assert!(r.eng.apply_cmd(EngineCmd::SetCalZero(Some(r.cal))));
    let q0 = r.q;
    r.run(80, Some(BoardState::On));
    r.say(
        &format!("[{below} mm, age {age}] hold after the zeros that drop the trim"),
        q0,
    );
    assert!(r.eng.trim.dropped > 0, "premise: a drop");
    r
}

fn load(r: &mut Rig, id: u64, to: [f64; LEGS], secs: f64) -> bool {
    let from = r.eng.setpoint;
    let n = (secs / 0.005) as usize + 1;
    let poses: Vec<[f64; LEGS]> = (0..n)
        .map(|k| {
            let s = k as f64 / (n - 1) as f64;
            let w = s * s * s * (10.0 - 15.0 * s + 6.0 * s * s);
            core::array::from_fn(|i| from[i] + w * (to[i] - from[i]))
        })
        .collect();
    r.eng.traj.load(
        id,
        secs / (n - 1) as f64,
        &poses,
        &crate::engine::spline_curvature(&poses),
    ) && r.eng.apply_cmd(EngineCmd::StartTrajectory { start_t: r.t })
}

#[test]
fn ipcr1_frozen_by_a_drop() {
    for below in [5.0, 1.0, 0.5] {
        // Stop, a zero write, then the next motion
        let mut r = dropped(below, 0.0);
        let q0 = r.q;
        r.eng.apply_cmd(EngineCmd::Stop);
        r.run(800, Some(BoardState::On));
        r.say("  Stop", q0);
        let q0 = r.q;
        r.cal = r.cal.map(|c| 0.2 * c);
        r.eng.apply_cmd(EngineCmd::SetCalZero(Some(r.cal)));
        r.run(800, Some(BoardState::On));
        r.say("  zero write (a fifth) after the Stop", q0);
        let q0 = r.q;
        let pose = r.eng.setpoint;
        for _ in 0..800 {
            r.eng.apply_cmd(EngineCmd::SetPoseTarget {
                pose,
                expires_at: r.t + 0.05,
            });
            r.run(8, Some(BoardState::On));
        }
        r.say("  targets at rest: the trim comes back", q0);

        // Release, Enable
        for (what, on_first) in [("  off, on", false), ("  guard trip, off, on", true)] {
            let mut r = dropped(below, 0.0);
            if on_first {
                r.eng.trip_on(crate::safety::GuardTrip::NonFiniteClock);
                r.run(8, Some(BoardState::On));
                r.tripped = None;
            }
            let q0 = r.q;
            r.hist.clear();
            r.run(400, Some(BoardState::Off));
            r.run(800, Some(BoardState::On));
            r.say(what, q0);
        }
        // The link goes for 0.4 s and is back with the drives on
        for age in [0.0, 0.002, 0.005] {
            let mut r = dropped(below, age);
            let q0 = r.q;
            r.eng.invalidate_motion(Abandon::LinkInterrupted);
            r.run(320, None);
            r.run(800, Some(BoardState::On));
            r.say(&format!("  link gone 0.4 s, reads {age} s old"), q0);
            // the board's silence hold with its frames still coming
            let mut r = dropped(below, age);
            let q0 = r.q;
            r.eng.invalidate_motion(Abandon::LinkInterrupted);
            r.run(800, Some(BoardState::On));
            r.say(
                &format!("  silence hold, frames coming, reads {age} s old"),
                q0,
            );
            // a host stall
            let mut r = dropped(below, age);
            let q0 = r.q;
            r.t += 0.3;
            r.run(800, Some(BoardState::On));
            r.say(&format!("  host stall 0.3 s, reads {age} s old"), q0);
        }
    }
}

#[test]
fn ipcr1_moves_from_the_edge() {
    for below in [5.0, 1.0, 0.5] {
        let mut r = dropped(below, 0.0);
        for (id, to) in [
            (1, ZERO_POSE),
            (2, [0.0, 0.0, 10.0, 0.0, 0.0, 0.0]),
            (3, ZERO_POSE),
        ] {
            let q0 = r.q;
            let ok = load(&mut r, id, to, 3.0);
            r.run(2600, Some(BoardState::On));
            r.say(&format!("  move {id} (taken {ok})"), q0);
        }
        // a stream that asks for the edge 10 s, then leaves it
        let (mut r, high) = on_at_z(below, 0.0);
        r.eng.apply_cmd(EngineCmd::SetCalZero(Some(r.cal)));
        for (what, pose, secs) in [("at the edge", high, 10), ("away from it", ZERO_POSE, 15)] {
            let q0 = r.q;
            let mut refused = 0;
            for _ in 0..secs * 100 {
                let taken = r.eng.apply_cmd(EngineCmd::SetPoseTarget {
                    pose,
                    expires_at: r.t + 0.05,
                });
                refused += u32::from(!taken);
                r.run(8, Some(BoardState::On));
            }
            let z = r.eng.setpoint[2];
            r.say(
                &format!(
                    "[{below} mm] stream {what} (refused {refused}, z {z:.3} of {:.3})",
                    pose[2]
                ),
                q0,
            );
        }
    }
}

/// No drop at all: a Stop in the middle of a ramp, then the re-seats that keep the drives on.
#[test]
fn ipcr1_frozen_by_a_stop_mid_ramp() {
    for (age, size) in [
        (0.002, 0.5f64),
        (0.002, 1.0),
        (0.002, 1.5),
        (0.002, 2.0),
        (0.005, 0.5),
    ] {
        for silence in [true, false] {
            let ik = symmetric_ik();
            let q_zero = ik.solve(&ZERO_POSE, None, None).unwrap();
            let mut eng = ControlEngine::new(ik, None, 800.0, 16);
            let (t, seq, q) = bring_on(&mut eng, q_zero);
            let cal = [size.to_radians(); LEGS];
            let mut r = Rig {
                eng,
                t,
                seq,
                q,
                cal,
                age,
                retell: false,
                k: 0,
                hist: vec![],
                tripped: None,
            };
            r.eng.apply_cmd(EngineCmd::SetCalZero(Some(cal)));
            r.run(80, Some(BoardState::On));
            r.eng.apply_cmd(EngineCmd::Stop);
            r.run(400, Some(BoardState::On));
            let q0 = r.q;
            r.hist.clear();
            r.eng.invalidate_motion(Abandon::LinkInterrupted);
            if !silence {
                r.run(320, None);
            }
            r.run(800, Some(BoardState::On));
            r.say(
                &format!(
                    "Stop mid-ramp, then {} (reads {age} s old)",
                    if silence {
                        "silence hold"
                    } else {
                        "link gone 0.4 s"
                    }
                ),
                q0,
            );
        }
    }
}
