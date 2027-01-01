//! What the engine sends the board across the Off -> On transition (max-physical-lab/stewart-platform-2-0#1489, #1377).
//!
//! The Python runner's targets follow the drives' reads until ON is seen, then hold the pose: one tick steps leg 0 by -0.0075 deg against reads that
//! crept +0.0007 deg a tick, 5858 deg/s^2 where the board's guard is 5000, and the board faults 2.4 ms after ON (contract-review, #1489). Does the
//! engine's own path across ON have that step? `step_mode` follows the measured angles while the drives are off and on the first ON tick
//! (`follow_truth`), then holds the pose it took from them (`ControlMode::Hold`), through `SourceSwitch`, which bridges a change of source.
//!
//! The reading is the board's own: `v = dq / dt` over the tick spacing, `|v2 - v1| / ((dt + dt_prev) / 2)`, over every target sent from the
//! first Off frame to a second after ON, against reads that creep the way the emulator's drives did (the plate rests: its reads are not the targets).
//! Measured (job 33563, the numbers of the cells below): the engine's first target is the pose it holds from then on, equal to the first ON read to
//! 1e-5 deg, and every target after it is the same: no step at ON, 0.0 deg/s^2 at every creep, every number of Off frames and every tick the
//! creep stops at, against the board's 5000. A step like the Python runner's would read in the thousands; 100 deg/s^2 is the bound here.
#![cfg(machine = "stewart")]
#![allow(clippy::unwrap_used, clippy::expect_used)]

use std::f64::consts::TAU;

use sp2_core::AXES;
use sp2_core::ZERO_POSE;
use sp2_core::engine::*;
use sp2_core::machine::stewart::kin::{CrankIK, LegGeom};
use sp2_core::wire::{BoardState, DriveState, QOK_ALL};

const DT: f64 = 1.0 / 800.0;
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

/// The engine fed one STATUS frame per tick, the plate at rest: the board reads `reads`, plus `creep` rad a tick in leg 0, whatever the targets are.
struct Run {
    eng: ControlEngine,
    t: f64,
    seq: u16,
    reads: [f64; AXES],
    sent: Vec<[f64; AXES]>,
}

impl Run {
    fn new() -> Self {
        let ik = symmetric_ik();
        let (q0, _) = ik.reach(&ZERO_POSE, None, None);
        Self {
            eng: ControlEngine::new(ik, None, 800.0, 4096),
            t: 0.0,
            seq: 0,
            reads: q0,
            sent: vec![],
        }
    }

    fn frame(&mut self, state: BoardState, creep_rad: f64) {
        self.t += DT;
        self.seq = self.seq.wrapping_add(1);
        self.reads[0] += creep_rad;
        let st = StatusSnapshot {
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
            t_s: [self.t; AXES],
            q_rad: self.reads,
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
            emergency_stop: false,
        });
        if let Some(q) = out.send_q {
            self.sent.push(q);
        }
    }

    /// The board's largest reading over the targets sent so far, deg/s^2 and the target's index.
    fn peak(&self) -> (f64, usize) {
        let mut peak = (0.0f64, 0);
        for k in 2..self.sent.len() {
            for leg in 0..AXES {
                let v2 = (self.sent[k][leg] - self.sent[k - 1][leg]) / DT;
                let v1 = (self.sent[k - 1][leg] - self.sent[k - 2][leg]) / DT;
                let a = (v2 - v1).abs().to_degrees() / DT;
                if a > peak.0 {
                    peak = (a, k);
                }
            }
        }
        peak
    }
}

/// Drives off for `off` frames, then on for a second, reads creeping `creep_deg` a tick in leg 0 the whole time (stopping `stop_after` ticks into
/// the ON second, when given).
fn across_on(off: usize, creep_deg: f64, stop_after: Option<usize>) -> (f64, usize) {
    let mut r = Run::new();
    let c = creep_deg.to_radians();
    for _ in 0..off {
        r.frame(BoardState::Off, c);
    }
    for k in 0..800 {
        let creep = if stop_after.is_some_and(|n| k >= n) {
            0.0
        } else {
            c
        };
        r.frame(BoardState::On, creep);
    }
    assert_eq!(r.eng.state, MachineState::On);
    assert!(
        r.sent.len() >= 700,
        "the engine sent {} targets in the ON second",
        r.sent.len()
    );
    r.peak()
}

#[test]
fn a_resting_plate_across_on_reads_nothing_near_the_guard() {
    let (peak, at) = across_on(900, 0.0, None);
    assert!(
        peak < 100.0,
        "a plate at rest: {peak:.1} deg/s^2 at target {at}"
    );
}

#[test]
fn reads_creeping_across_on_the_python_runners_step_is_not_in_the_engine() {
    for creep in [0.0007, 0.002, -0.0007] {
        for off in [900, 5, 3] {
            let (peak, at) = across_on(off, creep, None);
            assert!(
                peak < 100.0,
                "creep {creep} deg/tick, {off} off frames: {peak:.1} deg/s^2 at target {at}"
            );
        }
    }
}

/// The step the Python runner made was the creep stopping at once (the hold is a fixed pose): the same, here, at every tick of the ON second.
#[test]
fn creep_that_stops_at_any_tick_after_on_is_bridged() {
    let mut worst = (0.0f64, 0, 0);
    for stop in 0..20 {
        let (peak, at) = across_on(900, 0.0075, Some(stop));
        if peak > worst.0 {
            worst = (peak, stop, at);
        }
    }
    assert!(
        worst.0 < 100.0,
        "creep of 0.0075 deg/tick stopping {} ticks after ON: {:.1} deg/s^2 at target {}",
        worst.1,
        worst.0,
        worst.2
    );
}
