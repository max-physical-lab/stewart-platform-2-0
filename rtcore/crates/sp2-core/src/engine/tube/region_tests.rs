//! The filter in a certified cone (`Tube::in_region`): when it goes straight to its target, how it stops, and where the chain goes on once it is out.
#[cfg(test)]
use super::*;

/// The filter goes straight to the target only if all four hold; each case is refused by one of them alone, and next to one that is taken.
#[test]
fn the_filter_goes_straight_only_inside_the_region() {
    const REST: Pose = [0.0; LEGS];
    let (lo, hi) = crate::tag_grid::filter_spacing_window(800.0);
    let cone = |cap| TiltRegion::new([0.0, 0.0, 32.5], [0.0, 0.0, 94.925], cap).unwrap();
    let region = cone(20.0);
    // coordinates `off` mm above the cone, rolled by `roll` deg; a roll rate (deg/s), a climb (mm/s: 60 stops in some 0.4 mm)
    let at = |off: f64, roll: f64| [0.0, 0.0, 32.5 + off, roll, 0.0, 0.0];
    let rate = |v: f64| [0.0, 0.0, 0.0, v, 0.0, 0.0];
    let climb = |v: f64| [0.0, 0.0, v, 0.0, 0.0, 0.0];
    let mut tube = Tube::new();
    tube.enter(&region.pose(&at(0.0, 0.0)), Some(region));
    let edge = AIM_MM / region.rho() / DEG; // deg past the cap that are `AIM_MM` from the cone
    let to = at(0.0, 5.0);
    let cases = [
        ("on the cone", true, at(0.0, 0.0), REST, to),
        ("near it", true, at(0.95 * AIM_MM, 0.0), REST, to),
        ("off it", false, at(1.05 * AIM_MM, 0.0), REST, to),
        ("past the cap", false, at(0.0, 20.0 + 1.05 * edge), REST, to),
        (
            "off, stops near",
            false,
            at(1.05 * AIM_MM, 0.0),
            climb(-60.0),
            to,
        ),
        (
            "near, stops off",
            false,
            at(0.8 * AIM_MM, 0.0),
            climb(60.0),
            to,
        ),
        (
            "near, stops nearer",
            true,
            at(0.8 * AIM_MM, 0.0),
            climb(-60.0),
            to,
        ),
        ("target on", true, to, REST, at(0.9 * SAME_MM, 0.0)),
        ("target off", false, to, REST, at(1.1 * SAME_MM, 0.0)),
        ("target past the cap", false, to, REST, at(0.0, 20.1)),
        ("stops inside", true, at(0.0, 19.9), rate(-60.0), to),
        ("stops outside", false, at(0.0, 19.9), rate(60.0), to),
        ("stops far out", false, at(0.0, 0.0), rate(-500.0), to),
    ];
    for (what, straight, x, v, target) in cases {
        let mut f = PoseFilter::with_spacing_window(lo, hi);
        f.reset(x);
        f.v = v;
        assert_eq!(tube.in_region(&f, &target), straight, "{what}");
    }
    let mut f = PoseFilter::with_spacing_window(lo, hi);
    f.reset(at(0.0, 0.0));
    for (what, said) in [("none", None), ("another cone", Some(cone(10.0)))] {
        tube.certify(said);
        assert!(!tube.in_region(&f, &to), "in force: {what}");
    }
}

/// A filter that goes free in the region goes on so though rounding puts it, or the end of its stop, outside the distance it entered within.
#[test]
fn a_filter_free_in_the_region_stays_free() {
    let region = TiltRegion::new([0.0, 0.0, 32.5], [0.0, 0.0, 94.925], 20.0).unwrap();
    let at = |mm: f64| [0.0, 0.0, 32.5 + mm, 0.0, 0.0, 0.0];
    let mut tube = Tube::new();
    tube.enter(&region.pose(&at(0.0)), Some(region));
    let (mut f, target) = (PoseFilter::new(), [0.0, 0.0, 32.5, 9.0, 0.0, 0.0]);
    let mut free = |mm: f64| {
        f.reset(at(mm));
        tube.aim(&f, 1.0 / 800.0, &region.pose(&target), 0.0);
        tube.with_map(&Nowhere, |map| map.off_region(&f.x).is_some())
    };
    let a_hair_off = AIM_MM + 1e-9;
    assert_eq!(
        [a_hair_off, 0.0, a_hair_off].map(&mut free),
        [false, true, true]
    );
}

/// A stream that starts outside its cone is not free in it, though the filter was before: it comes in along the chain, from where the plate is.
#[test]
fn a_stream_that_starts_outside_the_region_is_not_free_in_it() {
    let region = TiltRegion::new([0.0, 0.0, 32.5], [0.0, 0.0, 94.925], 20.0).unwrap();
    let at = |mm: f64, roll: f64| region.pose(&[0.0, 0.0, 32.5 + mm, roll, 0.0, 0.0]);
    let (outside, target) = (at(10.0, 0.0), at(0.0, 9.0));
    let starts: [fn(&mut Tube, &Pose, TiltRegion); 2] = [
        |tube, at, region| tube.enter(at, Some(region)),
        |tube, at, _| tube.reset(at),
    ];
    for start in starts {
        let (mut tube, mut f) = (Tube::new(), PoseFilter::new());
        tube.enter(&at(0.0, 0.0), Some(region));
        f.reset(tube.coords(&at(0.0, 0.0)));
        tube.aim(&f, 1.0 / 800.0, &target, 0.0);
        assert!(tube.direct, "premise: free in the region");
        start(&mut tube, &outside, region);
        f.reset(tube.coords(&outside));
        tube.aim(&f, 1.0 / 800.0, &target, 0.0);
        assert!(!tube.direct);
        assert_eq!(tube.pts[..tube.len], [f.x, tube.coords(&target)]);
    }
}

/// Cranks that reach no pose.
struct Nowhere;

impl CrankMap for Nowhere {
    fn cranks(&self, _: &Pose) -> Option<Pose> {
        None
    }
}

/// The straight stop is one path at every spacing, that of the closest ticks, the longest or any in turn: planned from any speed it goes along the line of
/// that speed and ends where it was said to, also where the axes go at speeds of their own.
#[test]
fn the_straight_stop_ends_where_it_was_planned_at_every_spacing() {
    let (lo, hi) = crate::tag_grid::filter_spacing_window(800.0);
    let spacings: [&[f64]; 4] = [&[1.0 / 800.0], &[lo], &[hi], &[lo, 0.007, hi, 0.0021]];
    for v in [
        [0.0, 0.0, 0.0, 60.0, 0.0, 0.0],
        [0.0, 0.0, 0.0, -50.0, 3.0, 0.0],
        [0.0, 0.0, 0.0, 30.0, 45.0, 0.0],
        [20.0, 0.0, -5.0, 12.0, -40.0, 2.0],
    ] {
        for spacing in spacings {
            let mut f = PoseFilter::with_spacing_window(lo, hi);
            f.v = v;
            let end = f.straight_stop();
            f.tgt = end;
            for dt in spacing.iter().cycle() {
                let off = dist_to_segment(&f.x, &[0.0; LEGS], &end);
                assert!(off < 1e-5, "{v:?} at {spacing:?}: {off} mm off the line");
                if f.brake_scaled(*dt, 0.0).1 {
                    break;
                }
            }
            let miss = ball_dist(&f.x, &end);
            assert!(miss < 1e-5, "{v:?} at {spacing:?}: {miss} mm from its end");
        }
    }
}

/// Where the filter leaves the region off the cone, the chain goes on from the cone, not from where the filter stands (the distance it already has from
/// the cone is not given twice), and by way of the last target taken there: only from that one is the next target certified.
#[test]
fn the_chain_out_of_the_region_starts_on_the_cone() {
    let region = TiltRegion::new([0.0, 0.0, 32.5], [0.0, 0.0, 94.925], 20.0).unwrap();
    let at = |mm: f64, roll: f64| region.pose(&[0.0, 0.0, 32.5 + mm, roll, 0.0, 0.0]);
    let mut tube = Tube::new();
    tube.enter(&at(0.0, 0.0), Some(region));
    let mut f = PoseFilter::new();
    f.reset(tube.coords(&at(0.6, 0.0)));
    let (dt, target) = (1.0 / 800.0, at(0.0, 3.0));
    assert_eq!(tube.aim(&f, dt, &target, 0.0), tube.coords(&target));
    let mut nudged = target;
    nudged[0] += 6.0;
    tube.aim(&f, dt, &nudged, 0.0);
    tube.certify(None);
    let mut there = tube.clone();
    assert!(
        there.observe(&target).is_none(),
        "the last target taken is on the way"
    );
    assert!(tube.observe(&at(0.6, 0.0)).is_none());
    assert!(tube.observe(&at(1.1 * E_MM, 0.0)).is_some());
}

/// A filter that comes out of the region at speed is held in it, aimed at the last target there, for as long as it cannot turn onto the way to a later one,
/// whatever took it out and wherever the plate is seen on that way; once it can, it is let go.
#[test]
fn the_region_holds_a_filter_until_it_can_turn_out() {
    let cone = |cap| TiltRegion::new([0.0, 0.0, 32.5], [0.0, 0.0, 94.925], cap).unwrap();
    let region = cone(20.0);
    let at = |roll: f64, pitch: f64| region.pose(&[0.0, 0.0, 32.5, roll, pitch, 0.0]);
    let (dt, last, aside) = (1.0 / 800.0, at(6.0, 0.0), at(6.0, 9.0));
    let mut nudged = aside;
    nudged[0] += 6.0;
    let held =
        |tube: &Tube, f: &PoseFilter| tube.with_map(&Nowhere, |map| map.off_region(&f.x).is_some());
    let on_the_way = at(6.0, 4.0);
    for (what, said, target, seen) in [
        ("a target off it", Some(region), nudged, on_the_way),
        ("its end", None, aside, on_the_way),
        ("another cone", Some(cone(10.0)), aside, on_the_way),
        ("its end, at the last target", None, last, last),
    ] {
        let (lo, hi) = crate::tag_grid::filter_spacing_window(800.0);
        let (mut tube, mut f) = (Tube::new(), PoseFilter::with_spacing_window(lo, hi));
        tube.enter(&at(0.0, 0.0), Some(region));
        f.reset(tube.coords(&at(0.0, 0.0)));
        tube.aim(&f, dt, &last, 0.0);
        f.v = [0.0, 0.0, 0.0, 0.0, -50.0, 0.0];
        tube.certify(said);
        for _ in 0..3 {
            let aimed = tube.aim(&f, dt, &target, 1.0);
            assert_eq!(aimed, tube.coords(&last), "{what}: at speed");
            assert!(held(&tube, &f), "{what}: at speed");
            assert!(tube.observe(&seen).is_none(), "{what}");
        }
        f.reset(tube.coords(&last));
        assert_eq!(tube.aim(&f, dt, &target, 2.0), tube.coords(&target));
        assert!(!held(&tube, &f), "{what}: at rest");
        assert_eq!(tube.aim_age_s(2.0), 0.0, "{what}");
    }
}
