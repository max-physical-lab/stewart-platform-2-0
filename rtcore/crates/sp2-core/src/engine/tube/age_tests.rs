//! The age of the command the filter is aimed at (`Tube::aim_age_s`), by hand.
#[cfg(test)]
use super::*;

/// The age by hand, from the times handed in. Aimed at the latest target it is that target's own age. A filter at rest before a right-angle
/// corner cannot be aimed past it (the chord would cut it), so its age goes on from when the corner was received. The age stays with its vertex
/// when the chain is cut behind the filter and when the oldest targets are dropped for want of room.
#[test]
fn the_age_of_the_aim_counts_from_when_its_vertex_was_received() {
    const DT: f64 = 1.0 / 800.0;
    let xy = |x: f64, y: f64| [x, y, 0.0, 0.0, 0.0, 0.0];
    let near = |a: f64, b: f64| (a - b).abs() < 1e-9;
    let mut f = PoseFilter::new();
    f.reset(xy(0.0, 0.0));
    let mut tube = Tube::new();
    assert!(tube.aim_age_s(5.0).is_nan(), "no chain");
    tube.reset(&f.x);
    assert!(tube.aim_age_s(5.0).is_nan(), "no target yet");

    let (a, b, c) = (xy(20.0, 0.0), xy(20.0, 20.0), xy(0.0, 20.0));
    assert_eq!(tube.aim(&f, DT, &a, 10.0), a);
    assert!(near(tube.aim_age_s(10.4), 0.4), "no newer target came");
    assert_eq!(tube.aim(&f, DT, &a, 11.0), a);
    assert!(
        near(tube.aim_age_s(11.0), 0.0),
        "the same place, sent again"
    );
    for t in [11.25, 12.0] {
        assert_eq!(tube.aim(&f, DT, &b, t), a);
        assert!(near(tube.aim_age_s(t), t - 11.0), "aimed at a, at {t}");
    }
    f.reset(xy(20.0, 10.0));
    assert_eq!(tube.aim(&f, DT, &c, 13.0), b, "past a, before b");
    assert!(near(tube.aim_age_s(13.5), 1.5), "aimed at b");
    assert_eq!(tube.observe(&xy(10.0, 20.0)), None, "on the way to c");
    assert!(near(tube.aim_age_s(13.5), 1.5), "b is cut, the aim was b");

    f.reset(xy(0.0, 0.0));
    tube.reset(&f.x);
    assert!(near(tube.aim_age_s(14.0), 2.0), "the same stream goes on");
    tube.enter(&f.x, None);
    assert!(tube.aim_age_s(14.0).is_nan(), "another stream");
    let up = |k: usize| xy(20.0, 10.0 * k as f64);
    let mut aimed = f.x;
    for k in 0..CHAIN_CAP + 10 {
        aimed = tube.aim(&f, DT, &up(k), k as f64);
    }
    let dropped = tube.overflow() as usize;
    assert_eq!(dropped, 11, "the start and the targets 0 to 9");
    assert_eq!(aimed, up(dropped));
    assert!(near(tube.aim_age_s(300.0), 300.0 - dropped as f64));
}

/// In the certified cone the filter is aimed at the newest target, so the age is that target's own: past a corner the chain would stop at, and
/// while no newer one comes. Out of the cone the chain goes on from the last target taken in it, and the age is that one's while the filter is
/// aimed at it. Back in the cone it is the newest target's again, and from there the chain goes on once more when the cone is taken away.
#[test]
fn the_age_is_the_newest_targets_in_the_cone_and_out_of_it_the_last_ones_taken_in_it() {
    const DT: f64 = 1.0 / 800.0;
    let mut tube = Tube::new();
    tube.enter(
        &[0.0; LEGS],
        TiltRegion::new([0.0; 3], [0.0, 0.0, 100.0], 20.0),
    );
    let f = PoseFilter::new(); // (at rest, level)
    let a = tube.pose(&[0.0, 0.0, 0.0, 5.0, 0.0, 0.0]);
    let b = tube.pose(&[0.0, 0.0, 0.0, 5.0, 5.0, 0.0]);
    let off = tube.pose(&[20.0, 0.0, 0.0, 5.0, 5.0, 0.0]);
    // (target, received at, what the filter is aimed at, when that was received)
    let steps = [
        (a, 10.0, a, 10.0),
        (a, 10.0, a, 10.0),
        (b, 11.0, b, 11.0),
        (off, 12.0, b, 11.0),
        (off, 12.5, b, 11.0),
        (a, 13.0, a, 13.0),
    ];
    let check = |tube: &mut Tube, (target, rx_s, aimed, since): (Pose, f64, Pose, f64)| {
        assert_eq!(tube.aim(&f, DT, &target, rx_s), tube.coords(&aimed));
        let now = rx_s + 0.75;
        let age = tube.aim_age_s(now);
        assert!((age - (now - since)).abs() < 1e-9, "{age} s at {now}");
    };
    for step in steps {
        check(&mut tube, step);
    }
    tube.certify(None);
    check(&mut tube, (b, 14.0, a, 13.0));
}

/// Where the region has no room for a step toward the target the filter brakes, aimed at no target: the age goes on from the last one it went to, however
/// new the ones that come meanwhile are, and is the newest one's again once the filter goes to it.
#[test]
fn the_age_goes_on_while_the_filter_brakes_to_stay_in_the_cone() {
    const DT: f64 = 1.0 / 800.0;
    let region = TiltRegion::new([0.0, 0.0, 32.5], [0.0, 0.0, 94.925], 20.0).unwrap();
    let at = |roll: f64, pitch: f64| region.pose(&[0.0, 0.0, 32.5, roll, pitch, 0.0]);
    let near = |a: f64, b: f64| (a - b).abs() < 1e-9;
    let (lo, hi) = crate::tag_grid::filter_spacing_window(1.0 / DT);
    let (mut tube, target) = (Tube::new(), at(0.0, 20.0));
    let mut f = PoseFilter::with_spacing_window(lo, hi);
    tube.enter(&at(20.0, 0.0), Some(region));
    f.reset(tube.coords(&at(20.0, 0.0)));
    let goes = |tube: &mut Tube, f: &PoseFilter, rx_s: f64| {
        tube.aim(f, DT, &target, rx_s) == tube.coords(&target)
    };
    assert!(goes(&mut tube, &f, 10.0), "at rest");
    while goes(&mut tube, &f, 10.0) {
        f.v[4] += 1.0; // (along the cap: the brake from here ends farther and farther out of it)
        assert!(f.v[4] < 200.0, "it never brakes");
    }
    for t in [10.5, 11.0] {
        assert!(!goes(&mut tube, &f, t));
        assert!(near(tube.aim_age_s(t), t - 10.0), "braking at {t}");
    }
    f.v[4] = 0.0;
    assert!(goes(&mut tube, &f, 12.0));
    assert!(near(tube.aim_age_s(12.0), 0.0), "on its way again");
}
