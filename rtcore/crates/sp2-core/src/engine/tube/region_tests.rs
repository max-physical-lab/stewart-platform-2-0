//! The filter in a certified cone (`Tube::in_region`): when it goes straight to its target, when it brakes, and where the chain goes on once it is out.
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
        ("no stop known", false, at(0.0, 0.0), rate(-5000.0), to),
    ];
    let dt = 1.0 / 800.0;
    for (what, straight, x, v, target) in cases {
        let mut f = PoseFilter::with_spacing_window(lo, hi);
        f.reset(x);
        f.v = v;
        let aim = tube.in_region(&f, dt, &target);
        assert_eq!(aim == Some(target), straight, "{what}: {aim:?}");
    }
    let mut f = PoseFilter::with_spacing_window(lo, hi);
    f.reset(at(0.0, 0.0));
    for (what, said) in [("none", None), ("another cone", Some(cone(10.0)))] {
        tube.certify(said);
        assert!(tube.in_region(&f, dt, &to).is_none(), "in force: {what}");
    }
}

/// Along the cap toward a target a quarter round it: the filter speeds up as long as the brake after its next step ends in the region, then brakes to
/// where it still can, and has no way in the region at a speed it cannot shed there.
#[test]
fn a_step_after_which_the_brake_would_leave_the_region_is_not_taken() {
    let (lo, hi) = crate::tag_grid::filter_spacing_window(800.0);
    let region = TiltRegion::new([0.0, 0.0, 32.5], [0.0, 0.0, 94.925], 20.0).unwrap();
    let at = |roll: f64, pitch: f64| [0.0, 0.0, 32.5, roll, pitch, 0.0];
    let (dt, target) = (1.0 / 800.0, at(0.0, 20.0));
    let mut tube = Tube::new();
    tube.enter(&region.pose(&at(20.0, 0.0)), Some(region));
    let mut seen = Vec::new();
    for rate in 0..200 {
        let mut f = PoseFilter::with_spacing_window(lo, hi);
        f.reset(at(20.0, 0.0));
        f.v[4] = f64::from(rate);
        let brakes_to = stops_at(&f, dt, |x| region.dist(x) <= AIM_MM);
        let way = match tube.in_region(&f, dt, &target) {
            Some(aim) if aim == target => "to the target",
            Some(aim) => {
                assert_eq!(Some(aim), brakes_to, "{rate} deg/s");
                "brakes"
            }
            None => {
                assert_eq!(brakes_to, None, "{rate} deg/s");
                "none"
            }
        };
        if seen.last() != Some(&way) {
            seen.push(way);
        }
    }
    assert_eq!(seen, ["to the target", "brakes", "none"]);
}

/// `stops_at` is where the brake ends, at the greatest rate a chord of the cone gives (195 deg/s: 42 deg at 900 deg/s^2) and the closest spacing.
#[test]
fn the_stop_is_followed_to_its_end() {
    let (lo, hi) = crate::tag_grid::filter_spacing_window(800.0);
    for (rate, dt) in [(60.0, 1.0 / 800.0), (195.0, 1.0 / 800.0), (195.0, lo)] {
        let mut f = PoseFilter::with_spacing_window(lo, hi);
        f.v[3] = rate;
        let said = stops_at(&f, dt, |_| true);
        let mut ticks = 0;
        while !f.brake(dt).1 {
            ticks += 1;
            assert!(ticks < 5000, "the brake does not end");
        }
        assert_eq!(said, Some(f.x), "{rate} deg/s: {ticks} ticks at {dt} s");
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
