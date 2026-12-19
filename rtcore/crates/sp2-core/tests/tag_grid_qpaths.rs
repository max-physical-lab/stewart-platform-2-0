//! What the board reads of the pose filter when the tag spacing changes (max-physical-lab/stewart-platform-2-0#1309, #1485).
//!
//! The board (`accel_check`, `firmware/g474/core/fw_admit.c`) takes `v = dq / s` over the spacing `s` of the tags it is sent and reads
//! `|v2 - v1| / ((s1 + s2) / 2)`. The pose filter steps `v += a dt; x += v dt`, so the board reads `a * 2 rho / (1 + rho)`, `rho = s / s_prev`: twice the
//! filter's own acceleration when a spacing grows without bound. `PoseFilter::step` and `brake` plan under `tag_grid::a_cap`, which divides that
//! factor out; this file holds them to it.
//!
//! The plant is the one the filter's own budget is written against: a crank whose angle is the worst-case Jacobian row on the pose (0.50 deg/mm on each
//! linear axis, 2.60 deg/deg on each angular, all the same sign), so that a pose acceleration read through it is the filter's estimate of it, and a
//! pose that accelerates on every axis at once reads the most. The reading is computed from the crank angles alone, the board's way, and never from
//! anything inside the filter. The producers on the other side of the filter (`TrajectoryStore::eval`, the trim and switch ramps) have their own
//! cells: `tests/trajectory_reading.rs`, and the ramps' acceleration `RAMP_ACC` is a term of `A_G` itself.
#![allow(clippy::unwrap_used, clippy::expect_used)]

use sp2_core::LEGS;
use sp2_core::engine::PoseFilter;
use sp2_core::tag_grid::A_G;

/// The worst-case crank row: deg of crank per mm and per deg of pose.
const GAIN: [f64; LEGS] = [0.50, 0.50, 0.50, 2.60, 2.60, 2.60];

fn crank_deg(pose: &[f64; LEGS]) -> f64 {
    pose.iter().zip(GAIN).map(|(p, g)| p * g).sum()
}

/// What a run of tags read: the board's largest reading, in deg/s^2.
#[derive(Debug)]
struct Reading {
    peak: f64,
    /// The reading at the steps whose spacing grew by `rho >= 2`: where the cap binds.
    at_rise: f64,
}

/// The board's accel_check over crank angles `q` (deg) sent at tags `s` apart (`s[k]` is the spacing between frame `k - 1` and frame `k`).
/// Frames before `from` are the reference: the board has no velocity to compare until it has three.
fn read(q: &[f64], s: &[f64], from: usize) -> Reading {
    let mut r = Reading {
        peak: 0.0,
        at_rise: 0.0,
    };
    for k in from.max(2)..q.len() {
        let v2 = (q[k] - q[k - 1]) / s[k];
        let v1 = (q[k - 1] - q[k - 2]) / s[k - 1];
        let a = (v2 - v1).abs() / (0.5 * (s[k] + s[k - 1]));
        r.peak = r.peak.max(a);
        if s[k] / s[k - 1] >= 2.0 {
            r.at_rise = r.at_rise.max(a);
        }
    }
    r
}

const US: f64 = 1e-6;
/// Every axis at its limit at once: the distances in the proportion of the axes' accelerations (`STREAM_A_MAX`, 4500 mm/s^2 against 900 deg/s^2),
/// since the filter takes the axes to their targets together (#1521): with angles farther than that they hold the linear axes below their limits.
const TARGET: [f64; LEGS] = [400.0, 400.0, 400.0, 80.0, 80.0, 80.0];
/// The old worst case, angles farther than the limits' proportion: the coordinated filter holds the linear axes at 80 % of their limit (lim/e 9 s on
/// the angular axes against 11.25 s), the axes are cut by different shares, and the terms of the crank acceleration that cancelled with every axis at
/// its limit no longer do: the case the budget checks must still hold (#1521).
const TARGET_UNEQUAL: [f64; LEGS] = [400.0, 400.0, 400.0, 100.0, 100.0, 100.0];
const WARM: usize = 8;

/// A spacing sequence: `WARM` tags at its first spacing (the board's reference and the filter's `dt_prev`), then the sequence.
fn with_warmup(seq: &[f64]) -> Vec<f64> {
    let mut s = vec![seq[0]; WARM];
    s.extend_from_slice(seq);
    s
}

fn repeat(x: f64, n: usize) -> Vec<f64> {
    vec![x; n]
}

/// The pose filter driven toward `TARGET` (every axis at its limit at once) for the whole sequence.
fn step_reading(spacings: &[f64]) -> Reading {
    step_reading_to(&TARGET, spacings)
}

/// `step_reading` toward `target`.
fn step_reading_to(target: &[f64; LEGS], spacings: &[f64]) -> Reading {
    let s = with_warmup(spacings);
    let mut f = PoseFilter::new();
    let mut q = vec![crank_deg(&f.x)];
    for &dt in &s {
        q.push(crank_deg(&f.step(target, dt)));
    }
    // frame 0 is the reset pose; the spacing of frame k is s[k - 1]
    let mut sp = vec![s[0]];
    sp.extend_from_slice(&s);
    read(&q, &sp, WARM)
}

/// The pose filter brought to speed at 1.25 ms (300 tags), then braked over the sequence.
fn brake_reading(spacings: &[f64]) -> Reading {
    brake_reading_to(&TARGET, spacings)
}

/// `brake_reading` from the speed reached toward `target`.
fn brake_reading_to(target: &[f64; LEGS], spacings: &[f64]) -> Reading {
    let mut f = PoseFilter::new();
    let mut s = repeat(1250.0 * US, 300);
    let mut q = vec![crank_deg(&f.x)];
    for &dt in &s {
        q.push(crank_deg(&f.step(target, dt)));
    }
    let from = s.len();
    for &dt in spacings {
        q.push(crank_deg(&f.brake(dt).0));
        s.push(dt);
    }
    let mut sp = vec![s[0]];
    sp.extend_from_slice(&s);
    read(&q, &sp, from)
}

fn log_uniform(n: usize, lo: f64, hi: f64) -> Vec<f64> {
    let mut x = 0x2545_F491_4F6C_DD1Du64;
    (0..n)
        .map(|_| {
            x ^= x << 13;
            x ^= x >> 7;
            x ^= x << 17;
            let u = (x >> 11) as f64 / (1u64 << 53) as f64;
            lo * (hi / lo).powf(u)
        })
        .collect()
}

/// Spacing sequences in seconds: steady at the least, the nominal and the longest spacing; one rise of 2.5x and of 16x; a dip and its return; a
/// spacing that grows 10% a tick up to the longest and back; the worst alternation; and a log-uniform scatter over the whole range.
fn sequences() -> Vec<(&'static str, Vec<f64>)> {
    let lo = 312.5 * US;
    let nominal = 1250.0 * US;
    let hi = 5000.0 * US;
    let mut ramp = vec![];
    let mut s = lo;
    while s < hi {
        ramp.push(s);
        s *= 1.1;
    }
    ramp.push(hi);
    let down: Vec<f64> = ramp.iter().rev().copied().collect();
    ramp.extend(down);
    let mut dip = repeat(nominal, 20);
    dip.push(lo);
    dip.extend(repeat(nominal, 20));
    let mut alt = vec![];
    for _ in 0..40 {
        alt.push(lo);
        alt.push(hi);
    }
    vec![
        ("steady 0.3125 ms", repeat(lo, 60)),
        ("steady 1.25 ms", repeat(nominal, 60)),
        ("steady 5 ms", repeat(hi, 60)),
        (
            "rise 2.5x",
            [repeat(nominal, 20), repeat(3125.0 * US, 20)].concat(),
        ),
        ("rise 16x", [repeat(lo, 20), repeat(hi, 20)].concat()),
        ("dip and back", dip),
        ("10% a tick up and down", ramp),
        ("alternating 0.3125 / 5 ms", alt),
        ("log-uniform scatter", log_uniform(2000, lo, hi)),
    ]
}

#[test]
fn a_step_never_reads_over_the_budget_at_any_spacing_change() {
    let bound = A_G * (1.0 + 1e-9);
    for (target_name, target) in [("proportional", &TARGET), ("unequal cuts", &TARGET_UNEQUAL)] {
        for (name, seq) in sequences() {
            let r = step_reading_to(target, &seq);
            assert!(
                r.peak <= bound,
                "step, {target_name}, {name}: the board reads {:.1} against A_G {A_G:.1}",
                r.peak
            );
        }
    }
}

#[test]
fn a_brake_never_reads_over_the_budget_at_any_spacing_change() {
    let bound = A_G * (1.0 + 1e-9);
    for (target_name, target) in [("proportional", &TARGET), ("unequal cuts", &TARGET_UNEQUAL)] {
        for (name, seq) in sequences() {
            let r = brake_reading_to(target, &seq);
            assert!(
                r.peak <= bound,
                "brake, {target_name}, {name}: the board reads {:.1} against A_G {A_G:.1}",
                r.peak
            );
        }
    }
}

/// The cap is what holds, not a budget so small that nothing could exceed it: a spacing that grows 2x or more is read AT `A_G`, because the
/// filter plans every axis at its limit (13770 deg/s^2 of estimate against a cap of at most `A_G`), and the 16x rise reads there too.
#[test]
fn the_cap_binds_where_the_spacing_grows() {
    for (name, seq) in sequences()
        .into_iter()
        .filter(|(n, _)| n.starts_with("rise") || n.starts_with("alternating"))
    {
        for (kind, r) in [("step", step_reading(&seq)), ("brake", brake_reading(&seq))] {
            assert!(
                r.at_rise >= 0.99 * A_G,
                "{kind}, {name}: the rise reads {:.1}, the cap is A_G {A_G:.1}",
                r.at_rise
            );
        }
    }
}

/// The reading of a steady spacing is the filter's own budget: 3600 deg/s^2 for a step (`QDD_BUDGET`), under `A_G`, so the cap costs a steady
/// stream nothing.
#[test]
fn a_steady_spacing_is_not_slowed_by_the_cap() {
    for s in [312.5 * US, 1250.0 * US, 5000.0 * US] {
        let r = step_reading(&repeat(s, 60));
        assert!((r.peak - 3600.0).abs() < 1.0, "steady {s}: {:.1}", r.peak);
    }
}

/// A spacing the filter was not stepped over (a hold, a trajectory) is the one the next step's ratio is to: the board's previous spacing, whatever
/// produced the angle.
#[test]
fn a_spacing_noted_between_streams_is_the_one_the_next_step_is_capped_against() {
    let lo = 312.5 * US;
    let hi = 5000.0 * US;
    let mut f = PoseFilter::new();
    let mut s = repeat(1250.0 * US, WARM);
    let mut q = vec![crank_deg(&f.x)];
    for &dt in &s {
        q.push(crank_deg(&f.step(&[0.0; LEGS], dt)));
    }
    // a stretch the engine held (`note_spacing`, no step), at the least spacing, then the stream restarts at the longest
    for _ in 0..4 {
        f.note_spacing(lo);
        q.push(crank_deg(&f.x));
        s.push(lo);
    }
    let from = s.len();
    for _ in 0..20 {
        q.push(crank_deg(&f.step(&TARGET, hi)));
        s.push(hi);
    }
    let mut sp = vec![s[0]];
    sp.extend_from_slice(&s);
    let r = read(&q, &sp, from);
    assert!(
        r.peak <= A_G * (1.0 + 1e-9),
        "the first stream step after a held stretch reads {:.1}",
        r.peak
    );
    assert!(
        r.at_rise >= 0.99 * A_G,
        "the rise (16x) reads {:.1}",
        r.at_rise
    );
}
