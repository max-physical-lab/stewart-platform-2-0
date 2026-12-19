//! A whole-turn read step with the drives on trips the engine (#1282): the drives stop, and the trip is what the host
//! doubts the pose on. The judge itself is pinned in `safety/turnjump.rs`; these drive the engine through it, the way
//! the daemon does: a STATUS frame per tick, the plant following the commands it sends.
#![allow(clippy::unwrap_used, clippy::expect_used)]

use std::f64::consts::TAU;

use sp2_core::LEGS;
use sp2_core::engine::*;
use sp2_core::kin::{CrankIK, LegGeom, ZERO_POSE};
use sp2_core::safety::GuardTrip;
use sp2_core::safety::turnjump::TURN_RAD;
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
    }; LEGS];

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
    plant: [f64; LEGS],
    /// Added to the G474 stamps: a jump in them with the loop clock steady is a stretch the engine did not see.
    stamp_skew: f64,
}

impl Rig {
    fn new() -> Self {
        let ik = symmetric_ik();
        // The plant starts at the home pose's crank angles, the reads a board at home reports.
        let (q0, _) = ik.reach(&ZERO_POSE, None, None);
        Self {
            eng: ControlEngine::new(ik, None, 800.0, 200e-6, 1.0, 4096),
            t: 0.0,
            seq: 0,
            plant: q0,
            stamp_skew: 0.0,
        }
    }

    fn frame(&mut self, state: BoardState) -> TickOutput {
        self.frame_with(state, false)
    }

    /// One frame; `emergency_stop` is the operator's stop on this tick.
    fn frame_with(&mut self, state: BoardState, emergency_stop: bool) -> TickOutput {
        self.t += DT;
        self.seq = self.seq.wrapping_add(1);
        let st = StatusSnapshot {
            seq: self.seq,
            board_state: state,
            drives: [if state == BoardState::On {
                DriveState::On
            } else {
                DriveState::Off
            }; LEGS],
            clearable: false,
            now_s: self.t,
            off_s: 0.0,
            t_s: [self.t + self.stamp_skew; LEGS],
            q_rad: self.plant,
            qok: QOK_ALL,
            tgt: self.seq,
            ack: 0,
            cfg: 1,
            fw: 1,
            back_mask: None,
        };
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
    assert_eq!(r.frame(BoardState::Off).relabels, [0; LEGS]);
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
fn a_step_the_crank_could_make_across_lost_status_is_not_counted() {
    let mut r = Rig::new();
    r.bring_on();
    r.seq = r.seq.wrapping_add(10);
    r.stamp_skew += 0.2;
    r.plant[2] += TURN_RAD;
    assert_eq!(r.frame(BoardState::On).relabels, [0; LEGS]);
}

#[test]
fn a_step_across_lost_status_under_drive_is_motion_when_the_crank_could_make_it() {
    // #1109: the frames between two received reads were lost, and the stamps span 0.2 s: the crank could make a whole
    // turn over that, so the step is motion, not a relabel (the judge's rule; the loop clock stays steady).
    let mut r = Rig::new();
    r.bring_on();
    r.seq = r.seq.wrapping_add(10);
    r.stamp_skew += 0.2;
    r.plant[2] += TURN_RAD;
    let out = r.frame(BoardState::On);
    assert_eq!(out.tripped, None);
    assert_eq!(out.trips, 0);
    assert!(!out.power_stop);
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
fn a_half_turn_on_the_first_on_frame_after_off_trips_and_the_drives_run_once_the_host_clears_it() {
    let mut r = Rig::new();
    r.bring_on();
    r.frame(BoardState::Off);
    r.plant[2] += TURN_RAD;
    let out = r.frame(BoardState::On);
    assert_eq!(tripped_legs(&out.tripped), Some(0b100));
    assert_eq!(out.trips, 1);
    assert!(out.power_stop);
    assert_eq!(out.send_q, None);
    // The board goes Off and the host clears the trip: the next On frame drives, with no new trip.
    for _ in 0..10 {
        r.frame(BoardState::Off);
    }
    assert!(r.eng.apply_cmd(EngineCmd::ClearTrip));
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
fn on_frame(seq: u16, t: f64, q: [f64; LEGS]) -> StatusSnapshot {
    StatusSnapshot {
        seq,
        board_state: BoardState::On,
        drives: [DriveState::On; LEGS],
        clearable: false,
        now_s: t,
        off_s: 0.0,
        t_s: [t; LEGS],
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
