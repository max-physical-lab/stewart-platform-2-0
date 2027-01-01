//! The pose filter takes the axes to their target together, so a stream to a certified pose follows the straight segment the certificate covers
//! (max-physical-lab/stewart-platform-2-0#1521). Each axis on its own, the six arrive at different times and the path between is not the segment:
//! on the real rig the stream left the certified space on 56 of 312 certified rays, up to 30 mm / 26 deg off the segment.
//!
//! The yardstick is the certificate's own: the error ball (`space/error.py:36` `ERR`, e 1.5 mm, rho 150 mm/rad: `|dc| + rho * angle <= e`). A path
//! inside it of the segment is inside what the certificate was built for. Here the ball is read in pose space (the pose's mm plus rho times the
//! angles in rad), the rig's rotation centre taken at the pose's origin: a proxy, which is not the space check itself (the real rig's 312 rays,
//! checked by `Space.first_stop`, are in the commit of #1521).
#![cfg(machine = "stewart")]
#![allow(clippy::unwrap_used)]

use sp2_core::AXES;
use sp2_core::engine::PoseFilter;
use sp2_core::safety::accel::AccelGuard;

mod common;
use common::symmetric_ik;

const DT: f64 = 1.0 / 800.0;
/// How far past its end an axis may be: the arithmetic's residue of a stop (`pose_filter_overshoot` `DUST`).
const PAST_DUST: f64 = 1e-9;
/// The seconds a moving target takes along its segment.
const CARROT_S: f64 = 0.2;
/// The certificate's error ball: mm of position, and mm per rad of rotation (`space/error.py:36`).
const E: f64 = 1.5;
const RHO: f64 = 150.0;
/// A pose axis in mm-equivalent: positions as they are, angles (deg) as `RHO` mm per rad.
const SCALE: [f64; AXES] = [
    1.0,
    1.0,
    1.0,
    RHO * std::f64::consts::PI / 180.0,
    RHO * std::f64::consts::PI / 180.0,
    RHO * std::f64::consts::PI / 180.0,
];

/// The ball metric of `x` from the segment `0 -> end`: the nearest point of the segment in the mm-equivalent space, then the mm of the position plus
/// the mm-equivalent of the angles.
fn off_segment(x: &[f64; AXES], end: &[f64; AXES]) -> f64 {
    let (mut dd, mut xd) = (0.0, 0.0);
    for i in 0..AXES {
        let (d, p) = (end[i] * SCALE[i], x[i] * SCALE[i]);
        dd += d * d;
        xd += d * p;
    }
    let t = (xd / dd).clamp(0.0, 1.0);
    let (mut pos, mut ang) = (0.0, 0.0);
    for i in 0..AXES {
        let r = (x[i] - t * end[i]) * SCALE[i];
        if i < 3 {
            pos += r * r;
        } else {
            ang += r * r;
        }
    }
    pos.sqrt() + ang.sqrt()
}

/// What a stream came to.
struct Flight {
    /// The farthest the filter was from the segment (ball metric, mm).
    off: f64,
    /// The highest of each moving axis's progress spread: at a tick, the axes' fractions of their way (`x_i / end_i`) differ by this much (the
    /// least and the most of them), taken at the worst tick while every axis is under 90 % of its way.
    spread: f64,
    crank_unverified: u64,
    crank_shortfalls: u64,
    tripped: bool,
    left: u32,
    /// The farthest an axis went past its end, toward the side it travelled (mm, deg).
    past: f64,
    end: [f64; AXES],
    settled: bool,
}

/// Streams `target_at(k)` (`ticks` ticks at 800 Hz, from the zero pose) toward `end` through the board's guard, as `pose_filter_cranks` does, and
/// reads where the filter is against the segment `0 -> end`.
fn fly(end: [f64; AXES], ticks: usize, target_at: impl Fn(usize) -> [f64; AXES]) -> Flight {
    let ik = symmetric_ik();
    let mut f = PoseFilter::new();
    let mut g = AccelGuard::new();
    let mut q = ik.reach(&[0.0; AXES], None, None).0;
    let (mut off, mut spread, mut past, mut tripped, mut left, mut last_x) =
        (0.0_f64, 0.0_f64, f64::MIN, false, 0, [0.0; AXES]);
    let mut x = [0.0; AXES];
    for k in 0..ticks {
        x = f.step_with(&target_at(k), DT, &ik);
        let (nq, ok) = ik.reach(&x, Some(&q), None);
        if ok.iter().all(|&b| b) {
            (q, last_x) = (nq, x);
        } else {
            left += 1;
            f.reset(last_x);
        }
        tripped |= g.push((k as f64 + 1.0) * DT, &q).is_err();
        off = off.max(off_segment(&x, &end));
        for i in 0..AXES {
            if end[i] != 0.0 {
                past = past.max((x[i] - end[i]) * end[i].signum());
            }
        }
        let frac: Vec<f64> = (0..AXES)
            .filter(|&i| end[i].abs() > 1e-9)
            .map(|i| x[i] / end[i])
            .collect();
        if frac.iter().all(|&p| p < 0.9) {
            let (lo, hi) = frac
                .iter()
                .fold((f64::MAX, f64::MIN), |(l, h), &p| (l.min(p), h.max(p)));
            spread = spread.max(hi - lo);
        }
    }
    let settled = (0..AXES).all(|i| (x[i] - end[i]).abs() < 1e-3);
    Flight {
        off,
        spread,
        crank_unverified: f.crank_unverified(),
        crank_shortfalls: f.crank_shortfalls(),
        tripped,
        left,
        past,
        end,
        settled,
    }
}

/// Poses whose axes need very different times on their own (a long x, a short pitch, a mid yaw...), all inside the toy rig's reach.
fn targets() -> Vec<(&'static str, [f64; AXES])> {
    vec![
        ("x long, rest short", [24.0, -3.0, 4.0, 1.0, -0.5, 2.0]),
        ("all six", [18.0, -12.0, 10.0, 6.0, -4.0, 8.0]),
        ("angles and z", [3.0, 2.0, 22.0, 5.0, 9.0, -7.0]),
        ("yaw and y", [-2.0, 20.0, -6.0, 0.5, 1.0, 12.0]),
    ]
}

/// From rest to a far pose, the filter stays in the segment's error ball, and the axes keep to the proportion of their distances on the way.
#[test]
fn a_step_to_a_far_pose_follows_its_segment_inside_the_error_ball() {
    for (name, end) in targets() {
        let r = fly(end, 1600, |_| end);
        assert!(r.settled, "{name}: premise: the stream reaches {:?}", r.end);
        assert!(
            r.off <= E,
            "{name}: {:.3} mm from the segment, the ball is {E} mm",
            r.off
        );
        assert!(
            r.past <= PAST_DUST,
            "{name}: an axis went {:.3e} past its end",
            r.past
        );
        assert!(
            r.spread < 0.05,
            "{name}: the axes' progress differs by {:.3} of their way",
            r.spread
        );
    }
}

/// The same for a target that moves every tick along the segment in 0.2 s (a slider stream; on main this carrot takes the filter 2.7 to 16 mm off
/// the segment, the 0.6 s one 0.05 to 1.2 mm, which the ball hides): the filter follows it inside the ball.
#[test]
fn a_target_moving_along_the_segment_is_followed_inside_the_error_ball() {
    for (name, end) in targets() {
        let r = fly(end, 1600, |k| {
            let s = ((k as f64 + 1.0) * DT / CARROT_S).min(1.0);
            std::array::from_fn(|i| s * end[i])
        });
        assert!(r.settled, "{name}: premise: the stream reaches {:?}", r.end);
        assert!(
            r.off <= E,
            "{name}: {:.3} mm from the segment, the ball is {E} mm",
            r.off
        );
    }
}

/// Coordinating the axes takes nothing the board's guard allows away: no trip, no step the crank check could not prove, none it had to give up.
#[test]
fn the_coordinated_streams_never_trip_the_guard_or_leave_a_step_unproven() {
    for (name, end) in targets() {
        let r = fly(end, 1600, |_| end);
        assert!(!r.tripped, "{name}: the guard tripped");
        assert_eq!(r.left, 0, "{name}: a pose left the reach");
        assert_eq!(r.crank_unverified, 0, "{name}: a step went unproven");
        assert_eq!(r.crank_shortfalls, 0, "{name}: even the brake failed");
    }
}

/// A single axis moving is untouched: the one-axis stream of the older tests is step for step what the filter did before coordinating.
#[test]
fn one_axis_alone_moves_as_it_did_on_its_own() {
    let target = [30.0, 0.0, 0.0, 0.0, 0.0, 0.0];
    let r = fly(target, 1200, |_| target);
    assert!(r.settled && !r.tripped);
    assert!(r.off < 1e-9, "one axis left its own line: {}", r.off);
}
