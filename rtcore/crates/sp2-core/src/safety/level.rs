//! Trim ramp and stop-freeze settle (`host/rules/level.py`). Zero heap allocations.

use crate::LEGS;

use super::accel::A_TRIM;

/// Maximum trim ramp speed (crank rad/s).
pub const RAMP: f64 = 0.05;

/// Maximum trim ramp acceleration (1 rad/s^2, matching `A_TRIM`).
pub const RAMP_ACC: f64 = A_TRIM * std::f64::consts::PI / 180.0;

/// Move `cur` toward `want` (`None` = zero) over `dt` s at <= `RAMP` and `RAMP_ACC`.
/// Returns `(next_trim, next_speed)`. `next_trim` becomes `None` once both target and value are zero.
pub fn ramp(
    cur: Option<[f64; LEGS]>,
    want: Option<[f64; LEGS]>,
    dt: f64,
    v: Option<[f64; LEGS]>,
) -> (Option<[f64; LEGS]>, Option<[f64; LEGS]>) {
    if !dt.is_finite() || dt <= 0.0 {
        return (cur, v);
    }
    if cur.is_none() && want.is_none() {
        return (None, None);
    }
    if let (Some(c), Some(w)) = (cur, want)
        && v.is_none_or(|vel| vel.iter().all(|&x| x == 0.0))
        && w.iter().all(|x| x.is_finite())
        && c == w
    {
        return (Some(w), Some([0.0; LEGS]));
    }
    let c = cur.unwrap_or([0.0; LEGS]);
    let w = want.unwrap_or([0.0; LEGS]);
    let v0 = v.unwrap_or([0.0; LEGS]);
    let a = RAMP_ACC * dt;

    let mut out = [0.0; LEGS];
    let mut v1 = [0.0; LEGS];
    for i in 0..LEGS {
        let err = w[i] - c[i];
        let sign = if err > 0.0 {
            1.0
        } else if err < 0.0 {
            -1.0
        } else {
            0.0
        };
        let stop_mag = ((2.0 * RAMP_ACC * err.abs()).sqrt() - a).clamp(0.0, RAMP);
        let stop = sign * stop_mag;
        let dv = (stop - v0[i]).clamp(-a, a);
        let vi = v0[i] + dv;
        let oi = c[i] + vi * dt;
        let over = ((vi * dt - err) * sign >= 0.0) || (err.abs() <= a * dt && vi.abs() <= a);
        if over {
            out[i] = w[i];
            v1[i] = 0.0;
        } else {
            out[i] = oi;
            v1[i] = vi;
        }
    }
    let next_trim = if want.is_none() && out.iter().all(|&x| x == 0.0) {
        None
    } else {
        Some(out)
    };
    (next_trim, Some(v1))
}

/// Bring a Stop-frozen trim to rest at `RAMP_ACC` (`host/rules/level.py settle`).
pub fn settle(
    cur: Option<[f64; LEGS]>,
    dt: f64,
    v: Option<[f64; LEGS]>,
) -> (Option<[f64; LEGS]>, Option<[f64; LEGS]>) {
    if !dt.is_finite() || dt <= 0.0 {
        return (cur, v);
    }
    let (Some(c), Some(v0)) = (cur, v) else {
        return (cur, None);
    };
    let a = RAMP_ACC * dt;
    let mut out = [0.0; LEGS];
    let mut v1 = [0.0; LEGS];
    let mut any_v = false;
    for i in 0..LEGS {
        v1[i] = v0[i] - v0[i].clamp(-a, a);
        out[i] = c[i] + v1[i] * dt;
        any_v |= v1[i] != 0.0;
    }
    (Some(out), if any_v { Some(v1) } else { None })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn ramp_converges_smoothly_within_accel_cap() {
        let dt = 1.0 / 800.0;
        let target = [0.02; LEGS];
        let mut cur = None;
        let mut vel = None;
        for _ in 0..2000 {
            let (nc, nv) = ramp(cur, Some(target), dt, vel);
            if let (Some(v0), Some(v1)) = (vel, nv) {
                for i in 0..LEGS {
                    assert!(((v1[i] - v0[i]).abs() / dt) <= RAMP_ACC + 1e-6);
                }
            }
            cur = nc;
            vel = nv;
        }
        assert_eq!(cur, Some(target));
        assert_eq!(vel, Some([0.0; LEGS]));
    }
}
