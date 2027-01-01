//! Trim ramp and stop-freeze settle (`host/rules/level.py`). Zero heap allocations.

use crate::AXES;

use super::accel::A_TRIM;

/// Maximum trim ramp speed (crank rad/s).
pub const RAMP: f64 = 0.05;

/// Maximum trim ramp acceleration (1 rad/s^2, matching `A_TRIM`).
pub const RAMP_ACC: f64 = A_TRIM * std::f64::consts::PI / 180.0;

/// Move `cur` toward `want` (`None` = zero) over `dt` s at <= `RAMP` and `RAMP_ACC`.
/// Returns `(next_trim, next_speed)`. `next_trim` becomes `None` once target, value and speed are zero.
pub fn ramp(
    cur: Option<[f64; AXES]>,
    want: Option<[f64; AXES]>,
    dt: f64,
    v: Option<[f64; AXES]>,
) -> (Option<[f64; AXES]>, Option<[f64; AXES]>) {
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
        return (Some(w), Some([0.0; AXES]));
    }
    let c = cur.unwrap_or([0.0; AXES]);
    let w = want.unwrap_or([0.0; AXES]);
    let v0 = v.unwrap_or([0.0; AXES]);
    let a = RAMP_ACC * dt;

    let mut out = [0.0; AXES];
    let mut v1 = [0.0; AXES];
    for i in 0..AXES {
        let err = w[i] - c[i];
        // the speed that ends this step on the target: taken where it is no more than `a` from the speed it has and from rest, the next step's. (A target
        // met faster is passed and come back to: stopped dead on it, the trim alone would be read at up to 4545 deg/s^2, #1954.)
        let land = err / dt;
        if land.abs() <= a && (land - v0[i]).abs() <= a {
            (out[i], v1[i]) = (w[i], land);
            continue;
        }
        let stop = ((2.0 * RAMP_ACC * err.abs()).sqrt() - a).clamp(0.0, RAMP);
        v1[i] = v0[i] + (stop.copysign(err) - v0[i]).clamp(-a, a);
        out[i] = c[i] + v1[i] * dt;
    }
    let rests = want.is_none() && out.iter().chain(&v1).all(|&x| x == 0.0);
    ((!rests).then_some(out), Some(v1))
}

/// Bring a Stop-frozen trim to rest at `RAMP_ACC` (`host/rules/level.py settle`).
pub fn settle(
    cur: Option<[f64; AXES]>,
    dt: f64,
    v: Option<[f64; AXES]>,
) -> (Option<[f64; AXES]>, Option<[f64; AXES]>) {
    if !dt.is_finite() || dt <= 0.0 {
        return (cur, v);
    }
    let (Some(c), Some(v0)) = (cur, v) else {
        return (cur, None);
    };
    let a = RAMP_ACC * dt;
    let mut out = [0.0; AXES];
    let mut v1 = [0.0; AXES];
    let mut any_v = false;
    for i in 0..AXES {
        v1[i] = v0[i] - v0[i].clamp(-a, a);
        out[i] = c[i] + v1[i] * dt;
        any_v |= v1[i] != 0.0;
    }
    (Some(out), if any_v { Some(v1) } else { None })
}

#[cfg(all(test, machine = "stewart"))]
mod tests {
    use super::*;

    #[test]
    fn ramp_converges_smoothly_within_accel_cap() {
        let dt = 1.0 / 800.0;
        let target = [0.02; AXES];
        let mut cur = None;
        let mut vel = None;
        for _ in 0..2000 {
            let (nc, nv) = ramp(cur, Some(target), dt, vel);
            if let (Some(v0), Some(v1)) = (vel, nv) {
                for i in 0..AXES {
                    assert!(((v1[i] - v0[i]).abs() / dt) <= RAMP_ACC + 1e-6);
                }
            }
            cur = nc;
            vel = nv;
        }
        assert_eq!(cur, Some(target));
        assert_eq!(vel, Some([0.0; AXES]));
    }
}
