//! The latest stream target, reached along its chord over the time the sender leaves between two of them.
//!
//! The host sends a pose stream at up to 200 Hz and the loop ticks at 800 Hz: held between arrivals, a target is a staircase, and each step of
//! it, `dr`, jumps the filter's demand by `omega^2 dr`. The point here moves on from where it stands to the latest target instead, and is there
//! about when the next one is due. Arrivals are uneven (a tick or two early or late), so the time it takes is the longest of the last few
//! spacings: a target that comes early finds the point still on its way, not standing at the one before.
//!
//! It stays on what the host certified as the filter's own aim does (`tube.rs`): a chord that would pass the target before farther than
//! `AIM_MM` is not taken, the point goes on from that target.

use crate::LEGS;

use super::tube::{AIM_MM, dist_to_segment};

/// The longest span a chord is spread over (s): two spacings of a 200 Hz sender. A longer gap is a pause, not a cadence.
const SPAN_MAX_S: f64 = 0.010;
/// The spacings the span is the longest of. Replayed through the filter with a 200 Hz sender 0.6 ms (1 sigma) off its grid, a 60 Hz drag, rms
/// crank acceleration (deg/s^2) / lag: held 835 / 37.5 ms; the last spacing alone 482 / 40.0; the longest of two 383 / 41.2, of four 330 / 41.2.
const GAPS: usize = 4;

type Pose = [f64; LEGS];

#[derive(Debug, Clone, Copy)]
pub struct Ramp {
    from: Pose,
    to: Pose,
    /// A target that has arrived and is not yet taken up by a tick.
    next: Option<Pose>,
    /// When the latest target was taken up; none yet: `-inf`.
    t0: f64,
    /// The last spacings of the arrivals (s, each at most `SPAN_MAX_S`), and the longest of them.
    gaps: [f64; GAPS],
    span: f64,
}

impl Ramp {
    pub fn new(pose: Pose) -> Self {
        Self {
            from: pose,
            to: pose,
            next: None,
            t0: f64::NEG_INFINITY,
            gaps: [0.0; GAPS],
            span: 0.0,
        }
    }

    /// A target has arrived. One that repeats the last counts too: the spacing is the sender's, not that of its changes.
    pub fn arrive(&mut self, target: Pose) {
        self.next = Some(target);
    }

    /// The point at time `t` (s). A target that arrived since the last tick is set out for here; the first of a stream has no spacing to be
    /// spread over and is taken as it is, and so is the first after a clock that went back.
    pub fn at(&mut self, t: f64) -> Pose {
        if let Some(target) = self.next.take() {
            let here = self.point(t);
            let gap = t - self.t0;
            if gap.is_finite() && gap >= 0.0 {
                self.gaps.rotate_left(1);
                self.gaps[GAPS - 1] = gap.min(SPAN_MAX_S);
            } else {
                self.gaps = [0.0; GAPS];
            }
            self.span = self.gaps.iter().copied().fold(0.0, f64::max);
            self.from = if dist_to_segment(&self.to, &here, &target) <= AIM_MM {
                here
            } else {
                self.to
            };
            self.to = target;
            self.t0 = t;
        }
        self.point(t)
    }

    fn point(&self, t: f64) -> Pose {
        let age = t - self.t0;
        if !(0.0..self.span).contains(&age) {
            return self.to;
        }
        let u = age / self.span;
        std::array::from_fn(|i| self.from[i] + u * (self.to[i] - self.from[i]))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const TICK: f64 = 0.00125;

    fn x(v: f64) -> Pose {
        [v, 0.0, 0.0, 0.0, 0.0, 0.0]
    }

    /// A steady sender's staircase is a straight line one spacing late, and a target is reached when the next is due.
    #[test]
    fn a_steady_stream_is_a_line_one_spacing_late() {
        let mut r = Ramp::new(x(0.0));
        for k in 0..40u32 {
            if k % 4 == 0 {
                r.arrive(x(f64::from(k / 4)));
            }
            let got = r.at(f64::from(k) * TICK)[0];
            let want = (f64::from(k) / 4.0 - 1.0).max(0.0);
            assert!((got - want).abs() < 1e-9, "tick {k}: {got}, not {want}");
        }
    }

    /// Targets on a line at constant speed that arrive 3 and 5 ticks apart in turn are the same line: no jump where one is early, no stop where
    /// one is late.
    #[test]
    fn an_uneven_stream_is_a_line_too() {
        let mut r = Ramp::new(x(0.0));
        let mut last = 0.0;
        for k in 0..80u32 {
            if k % 8 == 0 || k % 8 == 3 {
                r.arrive(x(f64::from(k)));
            }
            let got = r.at(f64::from(k) * TICK)[0];
            assert!(
                k < 16 || (got - last - 1.0).abs() < 1e-9,
                "tick {k}: a step of {}",
                got - last
            );
            last = got;
        }
    }

    /// A stream that has repeated one target for a while starts to move over one spacing, not over `SPAN_MAX_S`.
    #[test]
    fn a_held_stream_starts_to_move_within_one_spacing() {
        let mut r = Ramp::new(x(0.0));
        for k in 0..400u32 {
            if k % 4 == 0 {
                r.arrive(x(0.0));
            }
            r.at(f64::from(k) * TICK);
        }
        r.arrive(x(4.0));
        r.at(400.0 * TICK);
        assert_eq!(r.at(404.0 * TICK), x(4.0));
    }

    /// The first target is taken as it is; after a pause the chord takes at most `SPAN_MAX_S`, and a target stays reached.
    #[test]
    fn a_first_target_is_not_spread_and_a_pause_is_not_a_cadence() {
        let mut r = Ramp::new(x(0.0));
        r.arrive(x(1.0));
        assert_eq!(r.at(1.0), x(1.0));
        r.arrive(x(5.0));
        assert_eq!(r.at(5.0), x(1.0));
        assert!((r.at(5.0 + SPAN_MAX_S / 2.0)[0] - 3.0).abs() < 1e-9);
        assert_eq!(r.at(5.001 + SPAN_MAX_S), x(5.0));
        assert_eq!(r.at(9.0), x(5.0));
    }

    /// A clock that goes back leaves the point at the latest target, not at the one before it, and starts the cadence anew.
    #[test]
    fn a_clock_that_goes_back_does_not_take_the_point_back() {
        let mut r = Ramp::new(x(0.0));
        r.arrive(x(1.0));
        r.at(1.0);
        r.arrive(x(2.0));
        r.at(1.005);
        assert_eq!(r.at(0.9), x(2.0));
        r.arrive(x(3.0));
        assert_eq!(r.at(0.905), x(3.0));
    }

    /// A target that comes early at a sharp corner does not cut it by more than the filter's aim may.
    #[test]
    fn an_early_target_does_not_cut_a_corner() {
        for leg in [0.5, 2.0, 5.0] {
            let corner = x(leg);
            let end = [leg, leg, 0.0, 0.0, 0.0, 0.0];
            let mut r = Ramp::new(x(0.0));
            r.arrive(x(0.0));
            r.at(1.0);
            r.arrive(corner);
            r.at(1.0 + 4.0 * TICK);
            r.arrive(end);
            for k in 5..12u32 {
                let p = r.at(1.0 + f64::from(k) * TICK);
                let d =
                    dist_to_segment(&p, &x(0.0), &corner).min(dist_to_segment(&p, &corner, &end));
                assert!(d <= AIM_MM, "leg {leg} mm, tick {k}: {d:.2} mm");
            }
            assert_eq!(r.at(1.1), end);
        }
    }
}
