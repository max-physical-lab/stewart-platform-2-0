//! A whole-turn read step with the drives on trips the engine (#1282): the drives stop, and the trip is what the host
//! doubts the pose on. The judge itself is pinned in `safety/turnjump.rs`; these drive the engine through it, the way
//! the daemon does: a STATUS frame per tick, the plant following the commands it sends.
#![cfg(machine = "stewart")]
#![allow(clippy::unwrap_used, clippy::expect_used)]

use std::f64::consts::TAU;

use sp2_core::AXES;
use sp2_core::ZERO_POSE;
use sp2_core::engine::*;
use sp2_core::machine::stewart::kin::{CrankIK, LegGeom};
use sp2_core::safety::GuardTrip;
use sp2_core::safety::turnjump::turn_rad;

const TURN_RAD: f64 = turn_rad(0);
use sp2_core::wire::{BoardState, DriveState, QOK_ALL};

const DT: f64 = 1.0 / 800.0;
/// Steady frames before a step: past the settle (`SETTLE_S`) of the first read, so only the step itself is judged.
const SETTLE_TICKS: usize = 900;

fn symmetric_ik() -> CrankIK {
    let center = [0.0, 0.0, 180.0];
    let r_base = 135.0;
    let r_plate = 110.0;
    let crank = 80.0;
    let mut legs = [LegGeom {
        upper: [0.0; 3],
        pivot: [0.0; 3],
        e1: [1.0, 0.0, 0.0],
        e2: [0.0, 0.0, 1.0],
        w: [0.0, 1.0, 0.0],
        c: crank,
        rod: 180.0,
    }; AXES];

    for (i, slot) in legs.iter_mut().enumerate() {
        let pair = (i / 2) as f64;
        let sign = if i % 2 == 0 { 1.0 } else { -1.0 };
        let base_ang = pair * (TAU / 3.0) + sign * 0.25;
        let plate_ang = pair * (TAU / 3.0) + sign * 0.18;
        let pivot = [r_base * base_ang.cos(), r_base * base_ang.sin(), 0.0];
        let upper = [r_plate * plate_ang.cos(), r_plate * plate_ang.sin(), 180.0];
        let radial = [base_ang.cos(), base_ang.sin(), 0.0];
        let tang = [-base_ang.sin() * sign, base_ang.cos() * sign, 0.0];
        let lower = [
            pivot[0] + crank * tang[0],
            pivot[1] + crank * tang[1],
            pivot[2],
        ];
        let rod = ((upper[0] - lower[0]).powi(2)
            + (upper[1] - lower[1]).powi(2)
            + (upper[2] - lower[2]).powi(2))
        .sqrt();
        *slot = LegGeom {
            upper,
            pivot,
            e1: tang,
            e2: [0.0, 0.0, 1.0],
            w: [radial[0], radial[1], 0.0],
            c: crank,
            rod,
        };
    }
    CrankIK::new(center, legs)
}

/// The engine, fed one STATUS frame per tick. The board reads `plant`, which follows the targets the engine sends.
struct Rig {
    eng: ControlEngine,
    t: f64,
    seq: u16,
    plant: [f64; AXES],
    /// Added to the G474 stamps: a jump in them with the loop clock steady is a stretch the engine did not see.
    stamp_skew: f64,
    /// A leg whose answer stopped coming: the board reports its last read (angle and stamp) while the
    /// plant keeps following the commands.
    held: Option<(usize, f64, f64)>,
}

impl Rig {
    fn new() -> Self {
        let ik = symmetric_ik();
        // The plant starts at the home pose's crank angles, the reads a board at home reports.
        let (q0, _) = ik.reach(&ZERO_POSE, None, None);
        Self {
            eng: ControlEngine::new(ik, None, 800.0, 4096),
            t: 0.0,
            seq: 0,
            plant: q0,
            stamp_skew: 0.0,
            held: None,
        }
    }

    fn frame(&mut self, state: BoardState) -> TickOutput {
        self.frame_with(state, false)
    }

    /// One frame; `emergency_stop` is the operator's stop on this tick.
    fn frame_with(&mut self, state: BoardState, emergency_stop: bool) -> TickOutput {
        self.t += DT;
        self.seq = self.seq.wrapping_add(1);
        let mut st = StatusSnapshot {
            seq: self.seq,
            board_state: state,
            drives: [if state == BoardState::On {
                DriveState::On
            } else {
                DriveState::Off
            }; AXES],
            clearable: false,
            now_s: self.t,
            off_s: 0.0,
            t_s: [self.t + self.stamp_skew; AXES],
            q_rad: self.plant,
            qok: QOK_ALL,
            tgt: self.seq,
            ack: 0,
            cfg: 1,
            fw: 1,
            back_mask: None,
        };
        if let Some((leg, q, stamp)) = self.held {
            st.q_rad[leg] = q;
            st.t_s[leg] = stamp;
        }
        let out = self.eng.step(TickInput {
            t: self.t,
            link_t: self.t,
            link_up: true,
            status: Some(st),
            emergency_stop,
        });
        if let Some(q) = out.send_q {
            self.plant = q;
        }
        out
    }

    /// Leg `leg` stops answering: the board keeps reporting its last read while the plant moves on.
    fn hold_leg(&mut self, leg: usize) {
        self.held = Some((leg, self.plant[leg], self.t));
    }

    fn release_leg(&mut self) {
        self.held = None;
    }

    /// Two Off frames, then On: the engine is On, and `SETTLE_TICKS` steady frames have passed.
    fn bring_on(&mut self) {
        self.frame(BoardState::Off);
        self.frame(BoardState::Off);
        for _ in 0..2 {
            self.frame(BoardState::On);
        }
        assert_eq!(self.eng.state, MachineState::On);
        for _ in 0..SETTLE_TICKS {
            self.frame(BoardState::On);
        }
    }
}

#[test]
fn a_whole_turn_read_step_under_drive_trips_and_stops_the_drives() {
    let mut r = Rig::new();
    r.bring_on();
    // The G474 relabels leg 2's turn: its read steps a whole turn while the drives stay on.
    r.plant[2] += TURN_RAD;
    let out = r.frame(BoardState::On);
    assert!(
        matches!(
            out.tripped,
            Some(GuardTrip::TurnRelabel { legs: 0b100, .. })
        ),
        "{:?}",
        out.tripped
    );
    assert!(out.power_stop, "the drives stop on the trip's tick");
    assert_eq!(out.send_q, None, "no target goes out with the trip");
    assert_eq!(out.trips, 1);
    // Still halted on the next frame: the same trip, not a new one.
    let next = r.frame(BoardState::On);
    assert_eq!(next.trips, 1);
    assert!(!next.power_stop);
    assert_eq!(next.send_q, None);
}

#[test]
fn the_same_step_with_the_drives_off_trips_nothing() {
    let mut r = Rig::new();
    r.frame(BoardState::Off);
    for _ in 0..SETTLE_TICKS {
        r.frame(BoardState::Off);
    }
    r.plant[2] += TURN_RAD;
    let out = r.frame(BoardState::Off);
    assert_eq!(out.tripped, None);
    assert_eq!(out.trips, 0);
    assert!(!out.power_stop);
}

#[test]
fn every_relabel_is_counted_per_leg_with_the_drives_off_and_on_and_the_count_stays() {
    // #1507: the host's continuity keeper stops following a leg once its count moves. With the drives off nothing trips, so the count is
    // the host's only word of the relabel; it is carried on every output after, the operator's stop included.
    let mut r = Rig::new();
    for _ in 0..=SETTLE_TICKS {
        r.frame(BoardState::Off);
    }
    assert_eq!(r.frame(BoardState::Off).relabels, [0; AXES]);
    r.plant[2] += TURN_RAD;
    let off = r.frame(BoardState::Off);
    assert_eq!((off.relabels, off.trips), ([0, 0, 1, 0, 0, 0], 0));
    assert_eq!(
        r.frame_with(BoardState::Off, true).relabels,
        [0, 0, 1, 0, 0, 0]
    );
    let mut r = Rig::new();
    r.bring_on();
    r.plant[0] += TURN_RAD;
    let on = r.frame(BoardState::On);
    assert_eq!((on.relabels, on.trips), ([1, 0, 0, 0, 0, 0], 1));
    assert_eq!(r.frame(BoardState::On).relabels, [1, 0, 0, 0, 0, 0]);
}

#[test]
fn a_step_across_lost_status_that_no_command_explains_is_a_relabel() {
    // #1985: frames between two received reads were lost and their stamps span 0.2 s, but the command stood
    // still over the span (a hold): the whole-turn step is where the leg was not sent, so it is a relabel.
    let mut r = Rig::new();
    r.bring_on();
    r.seq = r.seq.wrapping_add(10);
    r.stamp_skew += 0.2;
    r.plant[2] += TURN_RAD;
    let out = r.frame(BoardState::On);
    assert_eq!(tripped_legs(&out.tripped), Some(0b100));
    assert_eq!(out.relabels, [0, 0, 1, 0, 0, 0]);
    assert!(out.power_stop);
}

/// The legs of the whole-turn relabel the engine tripped on, when that is its trip.
fn tripped_legs(trip: &Option<GuardTrip>) -> Option<u8> {
    match trip {
        Some(GuardTrip::TurnRelabel { legs, .. }) => Some(*legs),
        _ => None,
    }
}

#[test]
fn a_relabel_while_an_earlier_trip_holds_the_drives_off_is_no_new_trip() {
    let mut r = Rig::new();
    r.bring_on();
    r.plant[2] += TURN_RAD;
    assert_eq!(r.frame(BoardState::On).trips, 1);
    // Another leg's turn while the board is still on: the first trip holds the drives off and keeps its cause.
    r.plant[0] += TURN_RAD;
    let out = r.frame(BoardState::On);
    assert_eq!(tripped_legs(&out.tripped), Some(0b100));
    assert_eq!(out.trips, 1);
    assert!(out.power_stop);
    assert_eq!(out.send_q, None);
}

#[test]
fn an_estop_tick_that_reads_a_relabel_is_the_trip_and_the_first_cause_latches() {
    let mut r = Rig::new();
    r.bring_on();
    r.plant[2] += TURN_RAD;
    let stopped = r.frame_with(BoardState::On, true);
    assert_eq!(tripped_legs(&stopped.tripped), Some(0b100));
    assert_eq!(stopped.trips, 1);
    assert!(stopped.power_stop);
    assert_eq!(stopped.send_q, None);
    r.plant[0] += TURN_RAD;
    let next = r.frame(BoardState::On);
    assert_eq!(tripped_legs(&next.tripped), Some(0b100));
    assert_eq!(next.trips, 1);
    assert!(next.power_stop);
    assert_eq!(next.send_q, None);
}

#[test]
fn an_estop_tick_alone_trips_nothing_and_a_relabel_after_it_trips_once() {
    let mut r = Rig::new();
    r.bring_on();
    let stopped = r.frame_with(BoardState::On, true);
    assert_eq!(stopped.tripped, None);
    assert_eq!(stopped.trips, 0);
    r.plant[2] += TURN_RAD;
    let out = r.frame(BoardState::On);
    assert_eq!(tripped_legs(&out.tripped), Some(0b100));
    assert_eq!(out.trips, 1);
    assert!(out.power_stop);
    assert_eq!(out.send_q, None);
}

#[test]
fn a_half_turn_on_the_first_on_frame_after_off_trips_and_the_drives_run_once_the_board_is_off_and_on_again()
 {
    let mut r = Rig::new();
    r.bring_on();
    r.frame(BoardState::Off);
    r.plant[2] += TURN_RAD;
    let out = r.frame(BoardState::On);
    assert_eq!(tripped_legs(&out.tripped), Some(0b100));
    assert_eq!(out.trips, 1);
    assert!(out.power_stop);
    assert_eq!(out.send_q, None);
    // The board goes Off and is enabled again: the first on-tick clears the trip and drives, with no new trip.
    for _ in 0..10 {
        r.frame(BoardState::Off);
    }
    let on = r.frame(BoardState::On);
    assert!(on.send_q.is_some(), "the drives run again");
    assert_eq!(on.tripped, None);
    assert_eq!(on.trips, 1);
    assert!(!on.power_stop);
}

#[test]
fn a_relabel_on_the_first_on_frame_after_a_trip_is_a_new_trip_before_the_host_clears_it() {
    let mut r = Rig::new();
    r.bring_on();
    r.plant[2] += TURN_RAD;
    assert_eq!(r.frame(BoardState::On).trips, 1);
    // The board goes Off: `halting` clears but the latch stays. The next On frame's relabel must trip, or its drives
    // would run over it: the engine clears the latch only on a driven tick, which is judged before it drives.
    r.frame(BoardState::Off);
    r.plant[1] += TURN_RAD;
    let out = r.frame(BoardState::On);
    assert_eq!(tripped_legs(&out.tripped), Some(0b010));
    assert_eq!(out.trips, 2);
    assert!(out.power_stop);
    assert_eq!(out.send_q, None);
}

/// A STATUS frame the board reports On, every leg read at `q` at stamp `t` on the G474's clock.
fn on_frame(seq: u16, t: f64, q: [f64; AXES]) -> StatusSnapshot {
    StatusSnapshot {
        seq,
        board_state: BoardState::On,
        drives: [DriveState::On; AXES],
        clearable: false,
        now_s: t,
        off_s: 0.0,
        t_s: [t; AXES],
        q_rad: q,
        qok: QOK_ALL,
        tgt: seq,
        ack: 0,
        cfg: 1,
        fw: 1,
        back_mask: None,
    }
}

#[test]
fn two_frames_drained_in_one_tick_are_judged_in_arrival_order() {
    let mut r = Rig::new();
    r.bring_on();
    let mut turned = r.plant;
    turned[2] += TURN_RAD;
    // After the last judged read (at `r.t`): frame A reads a whole turn on leg 2 20 ms on, and frame B 1.25 ms after A
    // reads the same. Frame B alone spans 21.25 ms from the last judged read, a span in which the crank can make a whole
    // turn at its top speed, so only A's own judgement trips.
    let a = on_frame(r.seq.wrapping_add(1), r.t + 0.020, turned);
    let b = on_frame(r.seq.wrapping_add(2), r.t + 0.020 + DT, turned);
    r.eng.judge_arrival(&a);
    r.eng.judge_arrival(&b);
    let out = r.eng.step(TickInput {
        t: b.now_s,
        link_t: b.now_s,
        link_up: true,
        status: Some(b),
        emergency_stop: false,
    });
    assert_eq!(tripped_legs(&out.tripped), Some(0b100));
    assert_eq!(out.trips, 1);
    assert!(out.power_stop);
    assert_eq!(out.send_q, None);
}

#[test]
fn a_fast_move_with_one_answer_missing_for_150_ms_trips_nothing() {
    // #1985: a 30 mm rise in 0.3 s; leg 2's answer is missing for 150 ms around the fastest of the move, so
    // its next read stands a half turn or more from its last, made by the crank moving on. No STATUS is lost
    // and the drives are on: the step is judged by what the crank could make in the gap between its reads.
    let mut r = Rig::new();
    r.bring_on();
    let poses: Vec<[f64; AXES]> = (0..=60)
        .map(|k| {
            let u = k as f64 / 60.0;
            [
                0.0,
                0.0,
                30.0 * (3.0 * u * u - 2.0 * u * u * u),
                0.0,
                0.0,
                0.0,
            ]
        })
        .collect();
    assert!(r.eng.traj.load(7, 0.005, &poses, &spline_curvature(&poses)));
    assert!(r.eng.apply_cmd(EngineCmd::StartTrajectory {
        id: 7,
        start_t: r.t,
    }));
    for _ in 0..60 {
        let out = r.frame(BoardState::On);
        assert_eq!(
            out.tripped, None,
            "the move itself tripped: {:?}",
            out.tripped
        );
    }
    r.hold_leg(2);
    let frozen = r.plant[2];
    for _ in 0..120 {
        let out = r.frame(BoardState::On);
        assert_eq!(out.tripped, None, "the silence tripped: {:?}", out.tripped);
    }
    let travelled = (r.plant[2] - frozen).abs();
    assert!(
        travelled >= TURN_RAD / 2.0,
        "premise: leg 2 travelled {travelled} rad in the silence, under half a turn"
    );
    r.release_leg();
    let out = r.frame(BoardState::On);
    assert_eq!(
        out.tripped, None,
        "the returning read tripped: {:?}",
        out.tripped
    );
    assert!(!out.power_stop);
    assert_eq!(out.relabels, [0; AXES]);
    assert!(out.send_q.is_some());
    for _ in 0..120 {
        let out = r.frame(BoardState::On);
        assert_eq!(out.tripped, None, "after the silence: {:?}", out.tripped);
    }
}

/// One cell of the silence matrix: leg 2's answer missing for `silence_ms` while the plate moves as
/// `kind` says, its count then standing `turns` whole turns off the command on the way back.
fn silence_cell(silence_ms: f64, turns: f64, kind: &str) {
    let mut r = Rig::new();
    r.bring_on();
    let (preroll, inject) = match kind {
        "still" => (0, turns * TURN_RAD),
        "slow" => (360, turns * TURN_RAD),
        "slow-against" => (360, -turns * TURN_RAD),
        "fast" => (60, turns * TURN_RAD),
        _ => (60, -turns * TURN_RAD),
    };
    if kind != "still" {
        let steps = if kind.starts_with("slow") { 300 } else { 60 };
        let poses: Vec<[f64; AXES]> = (0..=steps)
            .map(|k| {
                let u = k as f64 / steps as f64;
                [
                    0.0,
                    0.0,
                    30.0 * (3.0 * u * u - 2.0 * u * u * u),
                    0.0,
                    0.0,
                    0.0,
                ]
            })
            .collect();
        assert!(r.eng.traj.load(7, 0.005, &poses, &spline_curvature(&poses)));
        assert!(r.eng.apply_cmd(EngineCmd::StartTrajectory {
            id: 7,
            start_t: r.t,
        }));
    }
    for _ in 0..preroll {
        let out = r.frame(BoardState::On);
        assert_eq!(out.tripped, None, "the move tripped: {:?}", out.tripped);
    }
    r.hold_leg(2);
    let frozen = r.plant[2];
    let ticks = (silence_ms * 0.8).round() as usize;
    for _ in 0..ticks {
        let out = r.frame(BoardState::On);
        assert_eq!(out.tripped, None, "the silence tripped: {:?}", out.tripped);
    }
    let travelled = r.plant[2] - frozen;
    let net = travelled + inject;
    r.plant[2] += inject;
    r.release_leg();
    let out = r.frame(BoardState::On);
    // The returning read is a relabel exactly when both legs of the rule hold: the net step reaches half
    // a turn and the unexplained part (the injected turns) reaches half a turn.
    if net.abs() >= TURN_RAD / 2.0 && inject.abs() >= TURN_RAD / 2.0 {
        assert_eq!(
            tripped_legs(&out.tripped),
            Some(0b100),
            "{kind} {silence_ms} ms, {turns} turns: net step {} deg",
            net.to_degrees()
        );
        assert_eq!(out.relabels, [0, 0, 1, 0, 0, 0]);
        assert!(out.power_stop);
    } else {
        assert_eq!(
            out.tripped,
            None,
            "{kind} {silence_ms} ms, {turns} turns: net step {} deg",
            net.to_degrees()
        );
        assert_eq!(out.relabels, [0; AXES]);
        assert!(out.send_q.is_some());
    }
}

#[test]
fn turns_off_after_a_silence_are_told_at_the_returning_read() {
    // #1985, the reviewer's matrix: a drive that restarted or lost count in its own silence comes back
    // whole turns off the command, at every silence 46-470 ms and motion, and is a relabel at the read
    // that returns — except where the net step is under half a turn (fast against, one turn).
    for silence_ms in [46.0, 160.0, 320.0, 470.0] {
        // No turns off at all: the fast move the missing answer used to stop (#1985's 92-cell situation,
        // the command explaining every step at every speed and silence).
        for kind in ["still", "slow", "fast"] {
            silence_cell(silence_ms, 0.0, kind);
        }
        for turns in [1.0, 3.0, 5.0] {
            silence_cell(silence_ms, turns, "still");
            silence_cell(silence_ms, turns, "slow");
            silence_cell(silence_ms, turns, "slow-against");
            silence_cell(silence_ms, turns, "fast");
            silence_cell(silence_ms, turns, "fast-against");
        }
    }
}
