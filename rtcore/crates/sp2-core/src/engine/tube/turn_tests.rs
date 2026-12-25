//! What a turn costs (`Tube::turn_ok`).
use super::*;
use crate::tag_grid::{A_G, filter_spacing_window};

/// The filter may turn onto a way if the speed it has across it takes it no farther than 0.75 mm (written out here: what `AIM_MM` leaves of the ball) in the
/// time it takes to the end: the fastest such speed is found, and that time worked out by hand. The speed across is shed within the least spacing, which
/// costs a part of the crank budget; of what is left the way gets its share.
#[test]
fn a_turn_costs_the_speed_across_for_the_time_to_the_aim() {
    const GAINS: [f64; LEGS] = [0.41, 0.53, 0.67, 2.9, 2.3, 1.3];
    let (least, longest) = filter_spacing_window(800.0);
    for (aim, way) in [(40.0, 1.0), (25.0, -1.0), (15.0, -1.0)] {
        let mut f = PoseFilter::with_spacing_window(least, longest);
        f.follow_with(Some(GAINS));
        let mut tube = Tube::new();
        tube.reset(&[0.0; LEGS]);
        tube.push(&[0.0, 0.0, 0.0, way * aim, 0.0, 0.0], 0.0);
        let mut turns = |across: f64| {
            f.v[0] = across;
            tube.turn_ok(&f, 1.0 / 800.0, 1)
        };
        let (mut lo, mut hi) = (0.0, 20.0);
        assert!(turns(lo) && !turns(hi), "premise: {aim} deg");
        for _ in 0..50 {
            let mid = 0.5 * (lo + hi);
            if turns(mid) {
                lo = mid;
            } else {
                hi = mid;
            }
        }
        let left = A_G - GAINS[0] * lo / least;
        let along = left / (A_G + left) * A_G / GAINS[3];
        let off = lo * (2.0 * aim / along).sqrt();
        assert!(
            (off - 0.75).abs() < 1e-6,
            "{aim} deg: {off} mm at {lo} mm/s"
        );
    }
}
