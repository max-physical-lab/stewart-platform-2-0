//! What the pose filter's integration tests share.
#![allow(dead_code)]

pub mod cone_bench;

use sp2_core::AXES;
use sp2_core::engine::{PoseFilter, StatusSnapshot};
use sp2_core::machine::stewart::kin::{CrankIK, LegGeom};
use sp2_core::tag_grid::filter_spacing_window;
use sp2_core::wire::{BoardState, DriveState, QOK_ALL};
use std::f64::consts::TAU;

/// The symmetric toy rig (base radius 135, plate radius 110, crank 80, plate centre at z 180): its gain passes the fixed 0.50 deg/mm within ~25 mm of
/// its reach edge.
pub fn symmetric_ik() -> CrankIK {
    let center = [0.0, 0.0, 180.0];
    let (r_base, r_plate, crank) = (135.0, 110.0, 80.0);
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

/// The pose at `s` of the way from `a` to `b`.
pub fn lerp(a: &[f64; AXES], b: &[f64; AXES], s: f64) -> [f64; AXES] {
    std::array::from_fn(|i| a[i] + s * (b[i] - a[i]))
}

/// Numbers in [0, 1) drawn from `seed` (splitmix64).
pub fn draws(seed: u64) -> impl FnMut() -> f64 {
    let mut state = seed;
    move || {
        state = state.wrapping_add(0x9e37_79b9_7f4a_7c15);
        let z = (state ^ (state >> 30)).wrapping_mul(0xbf58_476d_1ce4_e5b9);
        let z = (z ^ (z >> 27)).wrapping_mul(0x94d0_49bb_1331_11eb);
        ((z ^ (z >> 31)) >> 11) as f64 / (1u64 << 53) as f64
    }
}

/// The pose filter as the engine builds it for its 800 Hz loop.
pub fn filter() -> PoseFilter {
    let (lo, hi) = filter_spacing_window(800.0);
    PoseFilter::with_spacing_window(lo, hi)
}

/// The board's STATUS at `t`: every drive read there, at `q`.
pub fn make_status(seq: u16, state: BoardState, t: f64, q: [f64; AXES]) -> StatusSnapshot {
    StatusSnapshot {
        seq,
        board_state: state,
        drives: [if state == BoardState::On {
            DriveState::On
        } else {
            DriveState::Off
        }; AXES],
        clearable: true,
        now_s: t,
        off_s: 0.0,
        t_s: [t; AXES],
        q_rad: q,
        qok: QOK_ALL,
        tgt: seq,
        ack: seq,
        cfg: 1,
        fw: 1,
        back_mask: None,
    }
}
