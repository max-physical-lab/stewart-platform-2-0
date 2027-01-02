//! Pose rotations, angle wrapping, and stack-only 6x6 linear solver.
//! Matches `kin/crankkernel.py` (`rpy_matrix`, `euler_rpy`, `_wrap`).

use std::f64::consts::PI;

use crate::AXES;

pub const DEG: f64 = PI / 180.0;

#[inline]
pub fn wrap(x: f64) -> f64 {
    x.sin().atan2(x.cos())
}

/// `R = Rz(yaw) * Ry(pitch) * Rx(roll)` (degrees in), row-major 9 entries.
#[inline]
pub fn rpy_matrix(roll_deg: f64, pitch_deg: f64, yaw_deg: f64) -> [f64; 9] {
    let (sr, cr) = (roll_deg * DEG).sin_cos();
    let (sp, cp) = (pitch_deg * DEG).sin_cos();
    let (sy, cy) = (yaw_deg * DEG).sin_cos();
    [
        cy * cp,
        cy * sp * sr - sy * cr,
        cy * sp * cr + sy * sr,
        sy * cp,
        sy * sp * sr + cy * cr,
        sy * sp * cr - cy * sr,
        -sp,
        cp * sr,
        cp * cr,
    ]
}

/// Inverse of `rpy_matrix`: `(roll, pitch, yaw)` in degrees.
#[inline]
pub fn euler_rpy(r: &[f64; 9]) -> [f64; 3] {
    let s = (-r[6]).clamp(-1.0, 1.0);
    [
        r[7].atan2(r[8]) / DEG,
        s.asin() / DEG,
        r[3].atan2(r[0]) / DEG,
    ]
}

#[inline]
pub fn dot3(a: [f64; 3], b: [f64; 3]) -> f64 {
    a[0] * b[0] + a[1] * b[1] + a[2] * b[2]
}

#[inline]
pub fn cross3(a: [f64; 3], b: [f64; 3]) -> [f64; 3] {
    [
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    ]
}

#[inline]
pub fn norm3(a: [f64; 3]) -> f64 {
    dot3(a, a).sqrt()
}

/// Solve `A * x = b` for a 6x6 system via Gaussian elimination with partial pivoting.
/// Returns `None` if singular or non-finite. Zero heap allocations.
pub fn solve_6x6(mut a: [[f64; AXES]; AXES], mut b: [f64; AXES]) -> Option<[f64; AXES]> {
    for col in 0..AXES {
        let mut pivot_row = col;
        let mut pivot_val = a[col][col].abs();
        for (row, r_data) in a.iter().enumerate().skip(col + 1) {
            let v = r_data[col].abs();
            if v > pivot_val {
                pivot_val = v;
                pivot_row = row;
            }
        }
        if !pivot_val.is_finite() || pivot_val < 1e-14 {
            return None;
        }
        if pivot_row != col {
            a.swap(col, pivot_row);
            b.swap(col, pivot_row);
        }
        let diag = a[col][col];
        for row in (col + 1)..AXES {
            let factor = a[row][col] / diag;
            a[row][col] = 0.0;
            for k in (col + 1)..AXES {
                a[row][k] -= factor * a[col][k];
            }
            b[row] -= factor * b[col];
        }
    }
    let mut x = [0.0f64; AXES];
    for row in (0..AXES).rev() {
        let mut sum = b[row];
        for k in (row + 1)..AXES {
            sum -= a[row][k] * x[k];
        }
        let v = sum / a[row][row];
        if !v.is_finite() {
            return None;
        }
        x[row] = v;
    }
    Some(x)
}

#[cfg(all(test, machine = "stewart"))]
mod tests {
    use super::*;

    #[test]
    fn rpy_roundtrip() {
        let pose = [7.5, -11.25, 16.0];
        let r = rpy_matrix(pose[0], pose[1], pose[2]);
        let back = euler_rpy(&r);
        for i in 0..3 {
            assert!((pose[i] - back[i]).abs() < 1e-12);
        }
    }

    #[test]
    fn solve_6x6_identity_and_general() {
        let mut a = [[0.0; AXES]; AXES];
        for (i, row) in a.iter_mut().enumerate() {
            row[i] = (i + 1) as f64;
            if i + 1 < AXES {
                row[i + 1] = 0.5;
            }
        }
        let x_true = [1.0, -2.0, 3.5, -0.25, 4.0, -1.5];
        let mut b = [0.0; AXES];
        for i in 0..AXES {
            for j in 0..AXES {
                b[i] += a[i][j] * x_true[j];
            }
        }
        let x = solve_6x6(a, b);
        assert!(x.is_some());
        if let Some(x) = x {
            for i in 0..AXES {
                assert!((x[i] - x_true[i]).abs() < 1e-12);
            }
        }
    }
}
