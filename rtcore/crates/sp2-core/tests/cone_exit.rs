//! A balance that leaves its certified cone while the plate is at speed (`Tube::aim`): by a target off the cone, or because the host's word for the cone ends.
//! The plate stays within the error ball of what is certified, the cone and the chain of the targets since. At the machine's own tick spacing.
#![allow(clippy::unwrap_used)]

use sp2_core::engine::TiltRegion;
use sp2_core::engine::tube::{Tube, ball_dist, dist_to_segment};
use sp2_core::kin::ZERO_POSE;
use sp2_core::wire::BoardState;

mod common;
use common::cone_bench::{Bench, DT, P, Tape, within_the_budget};

/// The certificate's error ball, mm (written out here: a wider `E_MM` is no better plate).
const BALL_MM: f64 = 1.5;

/// The host's word that comes with a target, if one does.
type Word = Option<Option<TiltRegion>>;

/// Drives the plate from `from` toward each of `stream` (s, pose, word) at its time, and gives the farthest it went from what is certified (mm) and when.
/// It comes to the last of them within a second.
fn farthest(what: &str, tape: &Tape, from: P, stream: &[(f64, P, Word)]) -> (f64, f64) {
    let region = tape.region();
    let mut cone = Tube::new();
    cone.enter(&ZERO_POSE, Some(region));
    let mut b = Bench::at(tape.ik, &from);
    b.say(Some(region));
    let (t0, mut next, mut far, mut out) = (b.t, 0, (0.0, 0.0), None);
    while b.t - t0 < stream.last().unwrap().0 + 1.0 {
        let t = b.t - t0;
        while next < stream.len() && stream[next].0 <= t {
            if let Some(word) = stream[next].2 {
                b.say(word);
            }
            next += 1;
        }
        b.send(stream[next - 1].1);
        out = Some(b.tick_after(DT, BoardState::On));
        let x = b.eng.setpoint;
        let on_a_chord = |to: &[(f64, P, Word)]| {
            let of_cone = |x: &P| cone.coords(x);
            dist_to_segment(&x, &to[0].1, &to[1].1).min(dist_to_segment(
                &of_cone(&x),
                &of_cone(&to[0].1),
                &of_cone(&to[1].1),
            ))
        };
        let off = stream[..next]
            .windows(2)
            .map(on_a_chord)
            .fold(region.dist(&cone.coords(&x)), f64::min);
        if off > far.0 {
            far = (off, t);
        }
    }
    println!("{what}: {:.3} mm at {:.4} s", far.0, far.1);
    let (end, last) = (b.eng.setpoint, stream.last().unwrap().1);
    assert!(
        ball_dist(&end, &last) < 0.01,
        "{what}: the plate stands at {end:?}, not at {last:?}"
    );
    within_the_budget(what, &b, &out.unwrap());
    far
}

/// The plate is under way across the cone at 300 mm/s of the ball metric when a target turns it aside, and 6 ms later one comes that is not in the cone, or
/// is and the cone's word has ended. (The stream a search for the farthest found, cut to its three targets: 6.5 mm.)
#[test]
fn a_balance_that_leaves_its_cone_at_speed_stays_in_the_ball() {
    let tape = Tape::load();
    let hair = tape.cap_deg + (0.034f64 / 244.925).to_degrees();
    let (from, turned) = (tape.tilted(-5.15, 14.16), tape.tilted(-20.73, 4.51));
    let aside = tape.tilted(-16.84, -13.05);
    let nudged = |x: P, by: f64| [x[0] + by, x[1], x[2], x[3], x[4], x[5]];
    let other = TiltRegion::new([0.0, 0.0, 32.5], [0.0, 0.0, 72.87], 23.61);
    assert!(other.is_some());
    let k = hair / tape.cap_deg;
    let ways: [(&str, P, Word); 5] = [
        ("in the cone", aside, None),
        (
            "a hair past the cap",
            tape.tilted(-16.852 * k, -13.067 * k),
            None,
        ),
        ("nudged off the cone", nudged(aside, 6.0), None),
        ("the word ends", aside, Some(None)),
        ("the word of another cone", aside, Some(other)),
    ];
    let mut worst = Vec::new();
    for (what, out, word) in ways {
        let stream = [
            (0.0, tape.tilted(-14.64, 15.49), None),
            (0.1365, turned, None),
            (0.1423, out, word),
        ];
        let (far, at) = farthest(what, &tape, from, &stream);
        worst.push((what, far, at));
    }
    assert!(worst.iter().all(|w| w.1 <= BALL_MM), "{worst:?}");
}
