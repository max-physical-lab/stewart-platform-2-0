//! Parity of the engine's two times (#1309): with `link_t == t`, which is what REAL (no clock file) always has, a tick's outputs are
//! what the engine gave before `TickInput` carried a link time. The fingerprint below was taken on origin/main 8353330cc, where
//! `TickInput` had no `link_t`; the scenario runs a pose stream into its TTL expiry, a trajectory and
//! a host stall, on tick times that are not a regular grid.
#![cfg(machine = "stewart")]
#![allow(clippy::unwrap_used)]

use std::f64::consts::{PI, TAU};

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

fn make_status(seq: u16, state: BoardState, t: f64, q: [f64; AXES]) -> StatusSnapshot {
    StatusSnapshot {
        seq,
        board_state: state,
        drives: [if state == BoardState::On {
            DriveState::On
        } else {
            DriveState::Off
        }; AXES],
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

/// FNV-1a over everything a tick hands out, in order. Numbers go in rounded to 1e-9 (rad or mm): the sine and cosine of two
/// machines differ in the last bits, and the fingerprint is the same on every machine that runs the suite.
struct Print(u64);

impl Print {
    fn word(&mut self, w: u64) {
        for b in w.to_le_bytes() {
            self.0 = (self.0 ^ u64::from(b)).wrapping_mul(0x0000_0100_0000_01b3);
        }
    }
    fn tick(&mut self, out: &TickOutput) {
        for v in out
            .send_q
            .iter()
            .flatten()
            .chain(&out.q_cmd)
            .chain(&out.pose)
        {
            self.word((v * 1e9).round() as i64 as u64);
        }
        self.word(u64::from(out.send_q.is_some()));
        self.word(u64::from(out.power_stop));
        self.word(u64::from(out.stream_expired));
        self.word(u64::from(out.lost_pose));
        self.word(u64::from(out.unreachable));
        self.word(out.trips);
        self.word(out.resynced);
        for b in format!("{:?}{:?}", out.state, out.mode_kind).bytes() {
            self.word(u64::from(b));
        }
    }
}

/// One tick at `t`, fed the status the board would hold at the last command.
fn go(eng: &mut ControlEngine, p: &mut Print, t: f64, seq: &mut u16, q: &mut [f64; AXES]) {
    let status = make_status(*seq, BoardState::On, t, *q);
    *seq = seq.wrapping_add(1);
    let out = eng.step(TickInput {
        t,
        link_t: t,
        link_up: true,
        status: Some(status),
        emergency_stop: false,
    });
    assert_eq!(out.trips, 0, "the scenario must not trip: {out:?}");
    p.tick(&out);
    if let Some(sent) = out.send_q {
        *q = sent;
    }
}

/// The tick time after `t`: a period, off by up to 8 % in a fixed pattern (the loop's lateness).
fn next(t: f64, k: usize) -> f64 {
    t + DT * (1.0 + 0.08 * (((k * 7) % 11) as f64 / 10.0 - 0.5))
}

#[test]
fn with_link_time_equal_to_tick_time_the_engine_gives_what_it_gave_before() {
    let ik = symmetric_ik();
    let q0 = ik.solve(&ZERO_POSE, None, None).unwrap();
    let mut eng = ControlEngine::new(ik, None, 800.0, 4096);
    let ramp: Vec<[f64; AXES]> = (0..=400)
        .map(|k| {
            let s = k as f64 / 400.0;
            [0.0, 0.0, 2.0 * (1.0 - (PI * s).cos()), 0.0, 0.0, 0.0]
        })
        .collect();
    assert!(eng.traj.load(7, DT, &ramp, &spline_curvature(&ramp)));
    let mut p = Print(0xcbf2_9ce4_8422_2325);
    let (mut t, mut k, mut seq, mut q) = (0.0, 0, 0u16, q0);
    // Off, then on: the engine takes the board's pose.
    for state in [
        BoardState::Off,
        BoardState::Off,
        BoardState::On,
        BoardState::On,
    ] {
        t += DT;
        let status = make_status(seq, state, t, q);
        seq += 1;
        let out = eng.step(TickInput {
            t,
            link_t: t,
            link_up: true,
            status: Some(status),
            emergency_stop: false,
        });
        p.tick(&out);
        if let Some(sent) = out.send_q {
            q = sent;
        }
    }
    // A trajectory.
    assert!(eng.apply_cmd(EngineCmd::StartTrajectory {
        id: 7,
        start_t: t + DT
    }));
    for _ in 0..420 {
        k += 1;
        t = next(t, k);
        go(&mut eng, &mut p, t, &mut seq, &mut q);
    }
    // A pose stream into its TTL expiry (40 ticks) and the brake after it.
    assert!(eng.apply_cmd(EngineCmd::SetPoseTarget {
        pose: [0.0, 0.0, 3.0, 0.0, 0.0, 0.0],
        expires_at: t + 0.05,
    }));
    for _ in 0..160 {
        k += 1;
        t = next(t, k);
        go(&mut eng, &mut p, t, &mut seq, &mut q);
    }
    // A host stall: the clock jumps a second, then the loop goes on.
    t += 1.0;
    for _ in 0..40 {
        k += 1;
        t = next(t, k);
        go(&mut eng, &mut p, t, &mut seq, &mut q);
    }
    assert_eq!(
        p.0, FINGERPRINT,
        "the outputs changed: {:#018x} (the fingerprint is {FINGERPRINT:#018x}; see its note)",
        p.0
    );
}

// Re-taken three times. #1488: the stored plan became the cubic spline through its samples (`TrajectoryStore::eval`); on origin/main 425c2c262 (linear
// interpolation, job 33448) this scenario hashed to 0x440b_64c6_8482_3c3d. #1490: the crank-stream stretch is gone from the scenario (the mode
// is gone). The same scenario, without that stretch, hashes to this value on the engine that still had CrankStream (b320ada29): what the
// engine does for the pose stream, the trajectory and the stall is as before. #1495: the pose filter now keeps its stop's margin for the
// declared window of tag spacings (to 25 ms: `tag_grid::FILTER_DT_MAX_S`) and takes a span over 5 ms in parts, and the stall's tick is stepped
// over its gap (to 25 ms), so the pose stream and the stall's outputs are the filter's new ones (was 0x897f_91b4_e61d_b0e3; job 33850). Round 2 of
// #1495: the bound is B* (exact, no longest-spacing term), a stop owed at the budget is paid whole, an axis at its target and still is allowed
// nothing, and the PD aims at the target again, so the same scenario gives these outputs (was 0x9b69_cda0_5125_e195). #1906: the pose of a tick is
// where the axis stands at the tick's own time on the path planned, not a velocity's step later (was 0x6bb8_11a9_99dc_f036).
const FINGERPRINT: u64 = 0x57ef_0767_01c4_051e;
