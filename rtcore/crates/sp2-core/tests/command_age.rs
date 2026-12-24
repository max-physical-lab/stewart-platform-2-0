//! The age of the command the plate follows (`TickOutput::aim_age_s`), and the count of the pose streams that ran out (#1876), through the engine.
#![allow(clippy::unwrap_used)]

use sp2_core::LEGS;
use sp2_core::engine::*;
use sp2_core::kin::ZERO_POSE;
use sp2_core::wire::{BoardState, DriveState, QOK_ALL};

mod common;
use common::symmetric_ik;

const DT: f64 = 1.0 / 800.0;
const TTL: f64 = 0.05;

/// The engine on a board that stands where it was last told to.
struct Rig {
    eng: ControlEngine,
    q: [f64; LEGS],
    seq: u16,
    t: f64,
}

impl Rig {
    fn on_at_rest() -> Self {
        let ik = symmetric_ik();
        let q = ik.solve(&ZERO_POSE, None, None).unwrap();
        let mut rig = Rig {
            eng: ControlEngine::new(ik, None, 800.0, 200e-6, 1.0, 4096),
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
        let drive = if state == BoardState::On {
            DriveState::On
        } else {
            DriveState::Off
        };
        let out = self.eng.step(TickInput {
            t: self.t,
            link_t: self.t,
            link_up: true,
            status: Some(StatusSnapshot {
                seq: self.seq,
                board_state: state,
                drives: [drive; LEGS],
                clearable: false,
                now_s: self.t,
                off_s: 0.0,
                t_s: [self.t; LEGS],
                q_rad: self.q,
                qok: QOK_ALL,
                tgt: self.seq,
                ack: 0,
                cfg: 1,
                fw: 1,
                back_mask: None,
            }),
            emergency_stop: false,
        });
        self.seq += 1;
        self.q = out.send_q.unwrap_or(self.q);
        out
    }

    /// A target `z` mm up; the link time it was received at.
    fn aim(&mut self, z: f64) -> f64 {
        assert!(self.eng.apply_cmd(EngineCmd::SetPoseTarget {
            pose: [0.0, 0.0, z, 0.0, 0.0, 0.0],
            expires_at: self.t + TTL,
        }));
        self.t
    }
}

/// It counts link time since the target was received. It goes on past the stream's TTL (no new target comes, and the plate holds where the last
/// one left it), and there is none before a stream and after a Hold.
#[test]
fn the_followed_commands_age_counts_on_past_the_streams_ttl_until_another_command() {
    let mut rig = Rig::on_at_rest();
    assert!(
        rig.tick(BoardState::On).aim_age_s.is_nan(),
        "a hold follows no stream"
    );
    let rx = rig.aim(0.2);
    let mut last = None;
    for k in 1..=160 {
        let out = rig.tick(BoardState::On);
        let age = rig.t - rx;
        assert!(
            (out.aim_age_s - age).abs() < 1e-9,
            "tick {k}: {} s, received {age} s ago",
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
    let rx = rig.aim(0.3);
    let armed = rig.tick(BoardState::On);
    assert_eq!((armed.stream_expired, armed.stream_expiries), (false, 1));
    assert!((armed.aim_age_s - (rig.t - rx)).abs() < 1e-9);
    assert!(rig.eng.apply_cmd(EngineCmd::Hold));
    assert!(
        rig.tick(BoardState::On).aim_age_s.is_nan(),
        "a hold follows no stream"
    );
    rig.aim(0.2);
    let mut again = rig.tick(BoardState::On);
    for _ in 0..60 {
        again = rig.tick(BoardState::On);
    }
    assert_eq!((again.stream_expired, again.stream_expiries), (true, 2));
}

/// An expired stream's last target is not what the plate follows once the machine was off and on again: the engine re-seats its hold to
/// where it found the machine, and neither the flag nor an age stays.
#[test]
fn a_machine_off_and_on_again_holds_no_expired_stream() {
    let mut rig = Rig::on_at_rest();
    rig.aim(0.2);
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
