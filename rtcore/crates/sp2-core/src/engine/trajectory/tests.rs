use super::*;

/// `load` is a copy: the spline is solved by the caller (`spline_curvature`, where the plan is staged), never on the real-time tick, so a
/// staged plan without its solve is refused rather than solved there (max-physical-lab/stewart-platform-2-0#1488).
#[test]
fn load_only_copies_and_refuses_a_plan_without_its_solve() {
    let mut store = TrajectoryStore::with_capacity(MAX_TRAJ_SAMPLES);
    let pts: Vec<[f64; AXES]> = (0..MAX_TRAJ_SAMPLES)
        .map(|k| core::array::from_fn(|i| if i == 0 { 0.001 * k as f64 } else { 0.0 }))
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
    let pts = [
        [0.0; AXES],
        core::array::from_fn(|i| if i == 0 { 10.0 } else { 0.0 }),
    ];
    assert!(store.load(1, 0.01, &pts, &spline_curvature(&pts)));
    let (mid, done) = store.eval(0.005);
    assert!(!done);
    assert!((mid[0] - 5.0).abs() < 1e-12);
    let (end, done) = store.eval(0.02);
    assert!(done);
    assert!((end[0] - 10.0).abs() < 1e-12);
}
