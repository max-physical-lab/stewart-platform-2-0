//! Runtime crank acceleration and jump guards (`host/safety/accel.py` & `realrun.py`).
//! Zero heap allocations on the hot path.

use std::f64::consts::PI;
use std::fmt;

use crate::AXES;

use crate::fw_cfg::ACCEL_LIM;
use crate::machine::JUMP_RAD;

pub const A_TRIM: f64 = 180.0 / PI; // 1 rad/s^2 in deg/s^2
pub const JUMP_PER_TICK_RAD: f64 = 2.0 * PI / 180.0;
pub const ENABLE_GAP_RAD: f64 = 3.0 * PI / 180.0;

#[derive(Debug, Clone, Copy, PartialEq)]
pub enum GuardTrip {
    Jump {
        gap_deg: f64,
        limit_deg: f64,
        ticks: f64,
        from_reads: bool,
    },
    NonFinite {
        leg: usize,
    },
    /// The loop clock is not a finite time: a fault in the clock, not a host stall. The engine holds its last command,
    /// and the drives stay on.
    NonFiniteClock,
    Accel {
        leg: usize,
        accel_deg_s2: f64,
        t: f64,
    },
    /// A leg's read stepped half a turn or more with the drives on: the G474 relabelled that leg's turn (turnjump.rs).
    TurnRelabel {
        legs: u8,
        was_deg: [f64; AXES],
    },
    /// The plate IMU's rotation over the window disagrees with the encoders' by `resid_deg` (machine/stewart/gyro.rs): a leg's crank slipped.
    #[cfg(machine = "stewart")]
    GyroResidual {
        resid_deg: f64,
    },
}

impl fmt::Display for GuardTrip {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::Jump {
                gap_deg,
                limit_deg,
                ticks,
                from_reads,
            } => {
                let src = if *from_reads {
                    "the drives' read"
                } else {
                    "the last tick's"
                };
                write!(
                    f,
                    "the host's angles jumped {gap_deg:.1} deg (> {limit_deg:.1} deg) from {src} angles in {ticks:.1} ticks"
                )
            }
            Self::TurnRelabel { legs, was_deg } => {
                write!(f, "the G474 read a whole turn under drive (")?;
                let mut first = true;
                for (i, deg) in was_deg.iter().enumerate() {
                    if ((*legs >> i) & 1) == 1 {
                        let sep = if first { "" } else { ", " };
                        write!(f, "{sep}leg {i} from {deg:.1} deg")?;
                        first = false;
                    }
                }
                write!(f, ")")
            }
            #[cfg(machine = "stewart")]
            Self::GyroResidual { resid_deg } => write!(
                f,
                "the plate IMU's rotation disagrees with the encoders' by {resid_deg:.2} deg over {} s (> {} deg): a crank slipped",
                crate::machine::stewart::gyro::WINDOW_S,
                crate::machine::stewart::gyro::THRESHOLD_DEG
            ),
            Self::NonFinite { leg } => write!(f, "non-finite crank angle on leg {leg}"),
            Self::NonFiniteClock => write!(
                f,
                "non-finite loop clock: held at the last command, the drives stay on"
            ),
            Self::Accel {
                leg,
                accel_deg_s2,
                t,
            } => write!(
                f,
                "the commanded crank accelerates {accel_deg_s2:.0} deg/s^2 (leg {leg}, t = {t:.4} s) > {:.0} deg/s^2",
                ACCEL_LIM[*leg]
            ),
        }
    }
}

impl std::error::Error for GuardTrip {}

/// Whether a reading of axis `i` is one the board takes.
#[inline]
pub fn within(acc: f64, i: usize) -> bool {
    acc <= ACCEL_LIM[i] * (1.0 + 1e-9)
}

/// Second divided difference `|dq/dt - v_prev| / ((dt + dt_prev) / 2)` per leg.
pub fn guard_reading(dq: &[f64; AXES], dt: f64, v_prev: &[f64; AXES], dt_prev: f64) -> [f64; AXES] {
    let denom = 0.5 * (dt + dt_prev);
    let mut out = [0.0; AXES];
    for i in 0..AXES {
        out[i] = (dq[i] / dt - v_prev[i]).abs() / denom;
    }
    out
}

/// Runtime crank acceleration guard (first 2 ticks establish velocity reference).
#[derive(Debug, Clone, Copy)]
pub struct AccelGuard {
    pub n: u64,
    pub prev_t: f64,
    pub prev_q_deg: [f64; AXES],
    pub prev_v_deg_s: [f64; AXES],
    pub prev_dt: f64,
    pub last_a: Option<[f64; AXES]>,
    pub last_dq_deg: [f64; AXES],
    pub last_dt: f64,
    pub last_dt_prev: f64,
}

impl Default for AccelGuard {
    fn default() -> Self {
        Self::new()
    }
}

impl AccelGuard {
    pub fn new() -> Self {
        Self {
            n: 0,
            prev_t: 0.0,
            prev_q_deg: [0.0; AXES],
            prev_v_deg_s: [0.0; AXES],
            prev_dt: 0.0,
            last_a: None,
            last_dq_deg: [0.0; AXES],
            last_dt: 0.0,
            last_dt_prev: 0.0,
        }
    }

    pub fn reset(&mut self) {
        *self = Self::new();
    }

    pub fn push(&mut self, t: f64, q_rad: &[f64; AXES]) -> Result<(), GuardTrip> {
        if !t.is_finite() {
            return Err(GuardTrip::NonFinite { leg: 0 });
        }
        let mut q_deg = [0.0; AXES];
        for i in 0..AXES {
            if !q_rad[i].is_finite() {
                return Err(GuardTrip::NonFinite { leg: i });
            }
            q_deg[i] = q_rad[i].to_degrees();
        }
        self.last_a = None;
        if self.n >= 1 && t > self.prev_t {
            let dt = t - self.prev_t;
            let mut dq = [0.0; AXES];
            for i in 0..AXES {
                dq[i] = q_deg[i] - self.prev_q_deg[i];
            }
            if self.n >= 2 {
                let a = guard_reading(&dq, dt, &self.prev_v_deg_s, self.prev_dt);
                self.last_a = Some(a);
                self.last_dq_deg = dq;
                self.last_dt = dt;
                self.last_dt_prev = self.prev_dt;
                // the leg furthest above its own limit
                let mut worst_leg = 0;
                let mut over = a[0] - ACCEL_LIM[0];
                for i in 1..AXES {
                    let by = a[i] - ACCEL_LIM[i];
                    if by > over || by.is_nan() {
                        over = by;
                        worst_leg = i;
                    }
                }
                let worst_a = a[worst_leg];
                if !within(worst_a, worst_leg) {
                    return Err(GuardTrip::Accel {
                        leg: worst_leg,
                        accel_deg_s2: worst_a,
                        t,
                    });
                }
            }
            for i in 0..AXES {
                self.prev_v_deg_s[i] = dq[i] / dt;
            }
            self.prev_dt = dt;
        }
        self.n += 1;
        self.prev_t = t;
        self.prev_q_deg = q_deg;
        Ok(())
    }
}

/// Check a frame's jump against the previous sent frame, or against the measured drive angles before the first send
/// after a reset. Every frame gets one tick's allowance however long the span since the previous frame: the allowance
/// never grows with a clock gap, so a late tick trips instead of walking. `ticks` is the span, for diagnosis only.
pub fn check_jump(
    q_rad: &[f64; AXES],
    last_sent: Option<(&[f64; AXES], f64)>,
    reads_rad: &[f64; AXES],
    t: f64,
    rate_hz: f64,
) -> Result<(), GuardTrip> {
    if !t.is_finite() {
        return Err(GuardTrip::NonFinite { leg: 0 });
    }
    for (i, &v) in q_rad.iter().enumerate() {
        if !v.is_finite() {
            return Err(GuardTrip::NonFinite { leg: i });
        }
    }
    let (reference, ticks, limits, from_reads) = match last_sent {
        Some((prev, prev_t)) => (prev, (t - prev_t) * rate_hz, JUMP_RAD, false),
        None => (reads_rad, 1.0, [ENABLE_GAP_RAD; AXES], true),
    };
    // the axis furthest past (or nearest) its own limit
    let (mut gap, mut limit) = (0.0f64, limits[0]);
    for i in 0..AXES {
        let d = (q_rad[i] - reference[i]).abs();
        if d - gap > limits[i] - limit || d.is_nan() {
            (gap, limit) = (d, limits[i]);
        }
    }
    if gap <= limit {
        Ok(())
    } else {
        Err(GuardTrip::Jump {
            gap_deg: gap.to_degrees(),
            limit_deg: limit.to_degrees(),
            ticks,
            from_reads,
        })
    }
}

#[cfg(all(test, machine = "stewart"))]
mod tests {
    use super::*;

    #[test]
    fn accel_guard_passes_clean_and_trips_above_limit() {
        let dt = 1.0 / 800.0;
        let mut g = AccelGuard::new();
        // Constant 4500 deg/s^2 parabola: q(t) = 0.5 * a * t^2
        let a_clean = 4500.0f64.to_radians();
        for k in 0..50 {
            let t = k as f64 * dt;
            let q = [0.5 * a_clean * t * t; AXES];
            assert!(g.push(t, &q).is_ok());
        }
        // Sudden 6500 deg/s^2 step trips.
        g.reset();
        let a_bad = 6500.0f64.to_radians();
        assert!(g.push(0.0, &[0.0; AXES]).is_ok());
        assert!(g.push(dt, &[0.0; AXES]).is_ok());
        let step = a_bad * dt * dt;
        assert!(matches!(
            g.push(2.0 * dt, &[step; AXES]),
            Err(GuardTrip::Accel { .. })
        ));
    }

    #[test]
    fn a_frame_over_one_tick_is_refused_after_a_late_tick() {
        // 100 ms late (80 ticks): a 5 degree frame is over the one-tick allowance, so it trips.
        let prev = [0.0; AXES];
        let mut q = prev;
        q[0] = 5.0_f64.to_radians();
        let out = check_jump(&q, Some((&prev, 0.0)), &[0.0; AXES], 0.1, 800.0);
        assert!(
            matches!(
                out,
                Err(GuardTrip::Jump { limit_deg, from_reads: false, .. })
                    if (limit_deg - 2.0).abs() < 1e-9
            ),
            "a 5 degree frame 100 ms late must trip the one-tick limit, got {out:?}"
        );
    }

    #[test]
    fn a_frame_within_one_tick_is_sent_after_a_late_tick() {
        let prev = [0.0; AXES];
        let mut q = prev;
        q[0] = 1.5_f64.to_radians();
        assert!(check_jump(&q, Some((&prev, 0.0)), &[0.0; AXES], 0.1, 800.0).is_ok());
    }

    /// The first frame after an Enable is judged against the drives' reads, at the enable gap (3 degrees), not the one-tick limit:
    /// 2026-11-27 an Enable sent each crank 9 degrees from where it stood and tore the rods apart (`host/served/realrun.py` ENABLE_GAP).
    /// A read that is not finite must refuse the frame (a NaN gap is no pass).
    #[test]
    fn an_enable_frame_more_than_the_enable_gap_from_the_reads_is_refused() {
        let reads = [0.1, -0.2, 0.3, -0.4, 0.5, -0.6];
        let mut near = reads;
        near[3] += 2.9_f64.to_radians(); // over one tick (2 degrees), under the enable gap
        assert!(check_jump(&near, None, &reads, 0.0, 800.0).is_ok());
        let far: [f64; AXES] = core::array::from_fn(|i| reads[i] + 9.0_f64.to_radians());
        let out = check_jump(&far, None, &reads, 0.0, 800.0);
        assert!(
            matches!(out, Err(GuardTrip::Jump { limit_deg, from_reads: true, .. }) if (limit_deg - 3.0).abs() < 1e-9),
            "a 9 degree Enable frame must trip the enable gap against the reads, got {out:?}"
        );
        let mut blind = reads;
        blind[2] = f64::NAN;
        let out = check_jump(&reads, None, &blind, 0.0, 800.0);
        assert!(
            matches!(
                out,
                Err(GuardTrip::Jump {
                    from_reads: true,
                    ..
                })
            ),
            "an Enable frame against a read that is not finite must trip, got {out:?}"
        );
    }

    #[test]
    fn the_limit_is_one_tick_for_any_span_of_one_tick_or_less() {
        let prev = [0.0; AXES];
        let mut q = prev;
        q[0] = 1.5_f64.to_radians();
        // 5.7 us is 0.00456 ticks at 800 Hz: a short span still admits one whole tick (pin).
        assert!(check_jump(&q, Some((&prev, 0.0)), &[0.0; AXES], 5.7e-6, 800.0).is_ok());
        let mut over = prev;
        over[0] = 2.5_f64.to_radians();
        for span in [5.7e-6, 1.0 / 800.0] {
            let out = check_jump(&over, Some((&prev, 0.0)), &[0.0; AXES], span, 800.0);
            assert!(
                matches!(out, Err(GuardTrip::Jump { limit_deg, .. }) if (limit_deg - 2.0).abs() < 1e-9),
                "a 2.5 degree frame over {span:e} s must trip the one-tick limit, got {out:?}"
            );
        }
    }
}
