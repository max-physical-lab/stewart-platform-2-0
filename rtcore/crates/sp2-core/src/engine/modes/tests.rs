#[cfg(test)]
use super::super::limits::{GAINS_NEAR_HOME, STREAM_A_MAX};
use super::*;
use crate::tag_grid::{A_G, a_cap_at, filter_spacing_window};

/// `load` is a copy: the spline is solved by the caller (`spline_curvature`, where the plan is staged), never on the real-time tick, so a
/// staged plan without its solve is refused rather than solved there (max-physical-lab/stewart-platform-2-0#1488).
#[test]
fn load_only_copies_and_refuses_a_plan_without_its_solve() {
    let mut store = TrajectoryStore::with_capacity(MAX_TRAJ_SAMPLES);
    let pts: Vec<[f64; LEGS]> = (0..MAX_TRAJ_SAMPLES)
        .map(|k| [0.001 * k as f64, 0.0, 0.0, 0.0, 0.0, 0.0])
        .collect();
    let curv = spline_curvature(&pts);
    assert_eq!(curv.len(), pts.len());
    assert!(store.load(1, 0.001, &pts, &curv));
    assert!(!store.load(2, 0.001, &pts, &curv[1..]));
    assert!(!store.load(3, 0.001, &pts, &[]));
    let mut nan = curv.clone();
    nan[5][0] = f64::NAN;
    assert!(!store.load(4, 0.001, &pts, &nan));
    assert_eq!(store.id(), 1);
}

#[test]
fn trajectory_store_interpolates_and_completes() {
    let mut store = TrajectoryStore::with_capacity(16);
    let pts = [[0.0; LEGS], [10.0, 0.0, 0.0, 0.0, 0.0, 0.0]];
    assert!(store.load(1, 0.01, &pts, &spline_curvature(&pts)));
    let (mid, done) = store.eval(0.005);
    assert!(!done);
    assert!((mid[0] - 5.0).abs() < 1e-12);
    let (end, done) = store.eval(0.02);
    assert!(done);
    assert!((end[0] - 10.0).abs() < 1e-12);
}

const DT: f64 = 1.0 / 800.0;
/// Crank gains of a cone, no two alike (deg per mm, deg per deg).
const CONE: [f64; LEGS] = [0.41, 0.53, 0.67, 2.9, 2.3, 1.3];

/// The engine's filter at 800 Hz, on a stream of the cone `CONE` (or, `None`, of no region), at rest at the origin.
fn following(gains: Option<[f64; LEGS]>) -> PoseFilter {
    let (least, greatest) = filter_spacing_window(800.0);
    let mut f = PoseFilter::with_spacing_window(least, greatest);
    f.follow_with(gains);
    f
}

fn near(a: f64, b: f64) -> bool {
    (a - b).abs() <= 1e-9 * b.abs()
}

/// What a step may ask of the cranks: in a cone the whole of `A_G` by the cone's own gains, one axis alone as much as all together; with no region the
/// fixed gains, the fixed limits of an axis and what the widest change of spacing leaves of `A_G`.
#[test]
fn a_step_from_rest_takes_the_whole_budget_of_its_stream() {
    let (least, greatest) = filter_spacing_window(800.0);
    let halved = a_cap_at(greatest / least);
    let streams = [
        (Some(CONE), CONE, CONE.map(|g| A_G / g), A_G),
        (None, GAINS_NEAR_HOME, STREAM_A_MAX, halved),
    ];
    for (said, gains, a_max, budget) in streams {
        let step = |to: [f64; LEGS]| {
            let mut f = following(said);
            f.step(&to, DT);
            f.v.map(|v| v / DT)
        };
        for axis in 0..LEGS {
            for way in [1.0, -1.0] {
                let mut to = [0.0; LEGS];
                to[axis] = way * 1000.0;
                let (a, most) = (step(to)[axis], a_max[axis].min(budget / gains[axis]));
                assert!(near(a, way * most), "axis {axis} alone: {a} of {most}");
            }
        }
        let a = step(a_max.map(|a| 10.0 * a));
        let asked: f64 = a.iter().zip(&gains).map(|(a, g)| a * g).sum();
        assert!(near(asked, budget), "all together: {asked} of {budget}");
    }
}

/// What an axis owes for its stop, and whether there is one: the constant deceleration that ends at the target, up to the most the stream gives the axis;
/// past the target or nearer than that stops, the stop of one step.
#[test]
fn the_stop_an_axis_owes_ends_at_its_target_or_in_one_step() {
    // (a spacing at which `a * dt / dt` is exact)
    let dt_min = 1.0 / 1024.0;
    for (said, a) in [(Some(CONE), A_G / CONE[3]), (None, STREAM_A_MAX[3])] {
        for way in [1.0, -1.0] {
            let owes = |v: f64, e: f64| {
                let mut f = following(said);
                f.v[3] = way * v;
                f.stop(3, way * e, dt_min)
            };
            let (v, reach) = (30.0, 30.0 * 30.0 / (2.0 * a));
            let (need, ends) = owes(v, 1.001 * reach);
            assert!(
                ends && (need * 1.001 / a - 1.0).abs() < 1e-8,
                "{need} of {a}"
            );
            assert_eq!(owes(v, 0.999 * reach), (a, false), "nearer than it stops");
            assert_eq!(owes(v, -1.0), (a, false), "past it, too fast for one step");
            assert_eq!(owes(a * dt_min, -1.0), (a, true), "past it, just one step");
            assert_eq!(owes(0.5, -1.0), (0.5 / dt_min, true), "past it, slow");
            assert_eq!(owes(0.0, -1.0), (0.0, true), "still");
        }
        let mut f = following(said);
        f.v[3] = -2.0 * a * dt_min;
        let mut to = [0.0; LEGS];
        to[3] = f64::NAN;
        assert_eq!(f.planned_stop(&to, dt_min)[3], a, "no target, fast");
        f.v[3] = -0.5;
        assert_eq!(f.planned_stop(&to, dt_min)[3], 0.5 / dt_min, "no target");
    }
}

/// Two stops that together owe more than the budget get all of it and no more, far from their targets and within the last step; one that owes the budget
/// but for rounding is paid whole.
#[test]
fn stops_that_owe_more_than_the_budget_get_the_budget() {
    let (i, j) = (3, 4);
    // the share of the budget each stop owes, and for how many steps it would go on
    for (share, steps) in [(0.525, 40.0), (0.8, 40.0), (0.9, 0.96)] {
        for way in [1.0, -1.0] {
            let mut f = following(Some(CONE));
            let mut to = [0.0; LEGS];
            for axis in [i, j] {
                let a = share * A_G / CONE[axis];
                f.v[axis] = way * a * steps * DT;
                to[axis] = way * f.v[axis].powi(2) / (2.0 * a);
            }
            let v = f.v;
            f.step(&to, DT);
            let shed = [i, j].map(|k| way * CONE[k] * (v[k] - f.v[k]) / DT);
            let asked: f64 = shed.iter().sum();
            assert!(near(asked, A_G), "{share} each: {asked} of {A_G}");
        }
    }
    let mut f = following(Some(CONE));
    let a = A_G / CONE[i] * (1.0 + 0.5 * BUDGET_EQUALITY);
    f.limits.a_max[i] *= 2.0;
    f.v[i] = 30.0;
    let mut to = [0.0; LEGS];
    to[i] = f.v[i].powi(2) / (2.0 * a) - AT_TARGET;
    let mut active = [false; LEGS];
    active[i] = true;
    let need = f.need(i, to[i], DT);
    assert!(CONE[i] * need > A_G, "premise: over by rounding");
    assert_eq!(f.allowed(&to, &active, DT)[i], need);
}

/// The last step of a stop ends at the target, wherever in the step that is, and rests there.
#[test]
fn a_stop_that_ends_inside_a_step_ends_at_the_target() {
    for part in [0.55, 0.8, 0.99] {
        for way in [1.0, -1.0] {
            let mut f = following(Some(CONE));
            // a stop at 0.9 of the most, `part` of a step long
            let a = 0.9 * A_G / CONE[3];
            f.v[3] = way * a * part * DT;
            let mut to = [0.0; LEGS];
            to[3] = way * 0.5 * a * (part * DT).powi(2);
            f.step(&to, DT);
            assert!(
                (f.x[3] - to[3]).abs() < 2.0 * AT_TARGET,
                "{} of {}",
                f.x[3],
                to[3]
            );
            assert_eq!(f.v[3], 0.0);
        }
    }
}

/// An axis on its way in goes as fast as still lets it stop at the target from the end of the step, and the pose is where that path stands then.
#[test]
fn the_fastest_way_in_is_the_one_that_can_still_stop() {
    let a = A_G / CONE[3];
    for dt in [DT, 5.0 * DT] {
        for way in [1.0, -1.0] {
            let mut f = following(Some(CONE));
            let v = 100.0;
            f.v[3] = way * v;
            let mut to = [0.0; LEGS];
            let e = v * v / (2.0 * a) + 0.7 * v * dt;
            to[3] = way * e;
            f.step(&to, dt);
            let (x, after) = (way * f.x[3], way * f.v[3]);
            assert!(near(x, 0.5 * (v + after) * dt), "{x} deg at {after}");
            assert!(near(after * after / (2.0 * a), e - x), "{after} deg/s");
        }
    }
}

/// An axis whose target is not known goes on at its speed; the dust of a speed at the target is dropped.
#[test]
fn an_axis_without_a_target_goes_on_and_dust_at_the_target_does_not() {
    let mut f = following(Some(CONE));
    f.v[0] = 7.0;
    f.v[3] = 0.5 * ACTIVE_EPS;
    let mut to = [0.0; LEGS];
    to[0] = f64::NAN;
    f.step(&to, DT);
    assert_eq!((f.x[0], f.v[0]), (7.0 * DT, 7.0));
    assert_eq!((f.x[3], f.v[3]), (0.0, 0.0));
}

/// An axis just past its target and still moving away sheds speed toward it: how near the target is does not make it go away faster.
#[test]
fn an_axis_leaving_its_target_slows_down() {
    for way in [1.0, -1.0] {
        let mut f = following(Some(CONE));
        let (v, e) = (0.5, 1e-4);
        f.v[3] = -way * v;
        let mut to = [0.0; LEGS];
        to[3] = way * e;
        f.step(&to, DT);
        let shed = (STREAM_OMEGA * STREAM_OMEGA * e + 2.0 * STREAM_OMEGA * v) * DT;
        assert!(near(way * f.v[3], shed - v), "{} deg/s", f.v[3]);
    }
}

/// The spacing a stop is planned for: the window's least spacing, or the step's own when it is shorter; with no window, the step's own (#2015).
#[test]
fn dt_min_is_the_least_of_the_window_and_the_step() {
    let (least, greatest) = filter_spacing_window(800.0);
    let f = following(Some(CONE));
    assert_eq!(f.dt_min(least), least);
    assert_eq!(f.dt_min(least * 0.5), least * 0.5);
    assert_eq!(f.dt_min(greatest), least);
    assert_eq!(PoseFilter::new().dt_min(least * 0.5), least * 0.5);
}

/// `traverse_time` for its number: the time to cover `dist` toward a target behind (a negative way, so a dropped `.abs()` answers infinity or
/// nothing), at the allowance along the way, counting a speed already along it; or `1 / omega` where that is longer (#2015).
#[test]
fn traverse_time_is_the_covering_time_at_the_allowance_along_the_way() {
    let scale: [f64; LEGS] = [1.0; LEGS];
    let cases: [(f64, f64); 3] = [(-30.0, 30.0), (0.0, 0.0), (30.0, -30.0)];
    for (v, v_along) in cases {
        let mut f = following(Some(CONE));
        f.v[3] = v;
        let mut tgt = [0.0; LEGS];
        tgt[3] = -40.0;
        let mut dir: [f64; LEGS] = [0.0; LEGS];
        dir[3] = -1.0;
        let active: [bool; LEGS] = std::array::from_fn(|i| {
            f.v[i].abs() > ACTIVE_EPS || (tgt[i] - f.x[i]).abs() > ACTIVE_EPS
        });
        let lim = f.allowed(&tgt, &active, f.dt_min(DT));
        let a = lim[3] * scale[3] / dir[3].abs();
        assert!(a > 0.0, "the allowance along the way: {a}");
        let v0 = v_along.max(0.0);
        let want = ((-v0 + (v0 * v0 + 2.0 * a * 40.0).sqrt()) / a).max(1.0 / f.omega);
        let got = f.traverse_time(&tgt, DT, &scale, 40.0, &dir, v_along);
        assert!(near(got, want), "v {v}: {got} of {want}");
    }
}
