//! The age of the command the plate follows (`TickOutput::aim_age_s`), and the count of the pose streams that ran out (#1876), through the engine:
//! along the chain of its targets, and straight to the newest one in a balance's certified cone.
#![cfg(machine = "stewart")]
#![allow(clippy::unwrap_used)]

use sp2_core::AXES;
use sp2_core::ZERO_POSE;
use sp2_core::engine::*;
use sp2_core::machine::stewart::TiltRegion;
use sp2_core::machine::stewart::tube::Tube;
use sp2_core::wire::BoardState;

mod common;
use common::{make_status, symmetric_ik};

type P = [f64; AXES];
const DT: f64 = 1.0 / 800.0;
const TTL: f64 = 0.05;

/// A balance's cone about the rig's home, and the pose of it at a tilt (deg).
fn cone() -> Option<TiltRegion> {
    TiltRegion::new([0.0; 3], [0.0, 0.0, 95.0], 12.0)
}

fn tilted(roll: f64, pitch: f64) -> P {
    let mut tube = Tube::new();
    tube.enter(&ZERO_POSE, cone());
    tube.pose(&[0.0, 0.0, 0.0, roll, pitch, 0.0])
}

/// The engine on a board that stands where it was last told to.
struct Rig {
    eng: ControlEngine,
    q: P,
    seq: u16,
    t: f64,
}

impl Rig {
    fn on_at_rest() -> Self {
        let ik = symmetric_ik();
        let q = ik.solve(&ZERO_POSE, None, None).unwrap();
        let mut rig = Rig {
            eng: ControlEngine::new(ik, None, 800.0, 4096),
            q,
            seq: 0,
            t: 0.0,
        };
        for state in [BoardState::Off, BoardState::On, BoardState::On] {
            rig.tick(state);
        }
        assert_eq!(rig.eng.state, MachineState::On);
        rig
    }

    fn tick(&mut self, state: BoardState) -> TickOutput {
        self.t += DT;
        let out = self.eng.step(TickInput {
            t: self.t,
            link_t: self.t,
            link_up: true,
            status: Some(make_status(self.seq, state, self.t, self.q)),
            emergency_stop: false,
        });
        self.seq += 1;
        self.q = out.send_q.unwrap_or(self.q);
        out
    }

    /// A target of the stream; the link time it was received at.
    fn aim(&mut self, pose: P) -> f64 {
        assert!(self.eng.apply_cmd(EngineCmd::SetPoseTarget {
            pose,
            expires_at: self.t + TTL,
        }));
        self.t
    }

    /// Streams `at(t)` at 120 Hz for `secs`: on every tick, the age of the newest target and the age the engine says.
    fn stream(&mut self, secs: f64, at: impl Fn(f64) -> P) -> Vec<(f64, f64)> {
        let (t0, mut sent, mut rx) = (self.t, -1.0, f64::NAN);
        let mut ages = Vec::new();
        while self.t - t0 < secs {
            let k = ((self.t - t0) * 120.0 + 1e-9).floor();
            if k > sent {
                sent = k;
                rx = self.aim(at(k / 120.0));
            }
            let out = self.tick(BoardState::On);
            ages.push((self.t - rx, out.aim_age_s));
        }
        ages
    }
}

/// It counts link time since the target was received, in the certified cone as on the chain. It goes on while no new target comes, past the
/// stream's TTL too (the plate brakes and holds where the last one left it), and there is none before a stream and after a Hold.
#[test]
fn the_followed_commands_age_counts_on_past_the_streams_ttl_until_another_command() {
    for region in [None, cone()] {
        let mut rig = Rig::on_at_rest();
        assert!(
            rig.tick(BoardState::On).aim_age_s.is_nan(),
            "a hold follows no stream"
        );
        rig.eng.apply_cmd(EngineCmd::StreamRegion(region));
        let rx = rig.aim(tilted(1.0, 0.0));
        let mut last = None;
        for k in 1..=160 {
            let out = rig.tick(BoardState::On);
            let age = rig.t - rx;
            assert!(
                (out.aim_age_s - age).abs() < 1e-9,
                "{region:?}, tick {k}: {} s, received {age} s ago",
                out.aim_age_s
            );
            assert_eq!(
                (out.stream_expired, out.stream_expiries),
                (age > TTL, u64::from(age > TTL)),
                "tick {k}"
            );
            last = Some(out.mode_kind);
        }
        assert_eq!(
            last,
            Some(ModeKind::Hold),
            "the brake ends in a hold, and the age still counts"
        );
        let rx = rig.aim(tilted(2.0, 0.0));
        let armed = rig.tick(BoardState::On);
        assert_eq!((armed.stream_expired, armed.stream_expiries), (false, 1));
        assert!((armed.aim_age_s - (rig.t - rx)).abs() < 1e-9);
        assert!(rig.eng.apply_cmd(EngineCmd::Hold));
        assert!(
            rig.tick(BoardState::On).aim_age_s.is_nan(),
            "a hold follows no stream"
        );
        // a stream that ran out is over once the host asks for a hold or a planned move
        for (ran_out, planned) in [(2, false), (3, true)] {
            rig.aim(tilted(1.0, 0.0));
            let mut out = rig.tick(BoardState::On);
            for _ in 0..160 {
                out = rig.tick(BoardState::On);
            }
            assert_eq!((out.stream_expired, out.stream_expiries), (true, ran_out));
            let stay = [rig.eng.setpoint; 8];
            assert!(rig.eng.traj.load(1, DT, &stay, &[[0.0; AXES]; 8]));
            assert!(rig.eng.apply_cmd(if planned {
                EngineCmd::StartTrajectory {
                    id: 1,
                    start_t: rig.t,
                }
            } else {
                EngineCmd::Hold
            }));
            let out = rig.tick(BoardState::On);
            assert!(
                !out.stream_expired && out.aim_age_s.is_nan(),
                "planned: {planned}"
            );
        }
    }
}

/// The plate leans round at 1 Hz, the ball is nudged for a while (targets 6 mm off the cone: `control/ballgate.py`, here with no easing), and it leans round
/// again. In the cone the command followed is the newest on every tick; off it the plate follows the chain, and what it follows is older; back in the
/// cone it is the newest again. The same stream with no cone falls behind from the first turn on.
#[test]
fn a_balance_follows_the_newest_command_in_its_cone_and_an_older_one_only_off_it() {
    let at = |t: f64| {
        let turn = t * std::f64::consts::TAU;
        let mut pose = tilted(5.0 * turn.sin(), 5.0 - 5.0 * turn.cos());
        if (1.0..1.5).contains(&t) {
            pose[0] += 6.0;
        }
        pose
    };
    let run = |region| {
        let mut rig = Rig::on_at_rest();
        rig.eng.apply_cmd(EngineCmd::StreamRegion(region));
        rig.stream(3.0, at)
    };
    // how much older than the newest target the oldest one followed on `ages` was, s
    let behind = |ages: &[(f64, f64)]| {
        ages.iter()
            .map(|(newest, followed)| followed - newest)
            .fold(f64::MIN, f64::max)
    };
    let (balance, chain) = (run(cone()), run(None));
    let [before, during, after] =
        [&balance[..800], &balance[800..1200], &balance[1600..]].map(behind);
    assert!(before.abs() < 1e-9, "in the cone: {before} s behind");
    assert!(during > 0.05, "off the cone: {during} s behind");
    assert!(after.abs() < 1e-9, "in the cone again: {after} s behind");
    assert!(
        behind(&chain[..800]) > 0.05,
        "no cone: {} s behind",
        behind(&chain[..800])
    );
}

/// An expired stream's last target is not what the plate follows once the machine was off and on again: the engine re-seats its hold to
/// where it found the machine, and neither the flag nor an age stays.
#[test]
fn a_machine_off_and_on_again_holds_no_expired_stream() {
    let mut rig = Rig::on_at_rest();
    rig.aim(tilted(1.0, 0.0));
    for _ in 0..80 {
        rig.tick(BoardState::On);
    }
    for _ in 0..2 {
        let off = rig.tick(BoardState::Off);
        assert!(
            off.aim_age_s.is_nan(),
            "a machine that is off follows nothing"
        );
    }
    rig.tick(BoardState::On);
    let on = rig.tick(BoardState::On);
    assert_eq!((on.state, on.stream_expired), (MachineState::On, false));
    assert!(on.aim_age_s.is_nan(), "{}", on.aim_age_s);
}
