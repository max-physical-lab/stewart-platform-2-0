//! Gravity-loaded backlash model (`kin/lash.py`).

use crate::LEGS;

use super::crank::{CrankIK, DEFAULT_FK_ITERS, DEFAULT_FK_TOL, KinError};
use super::rot::{cross3, dot3, norm3, rpy_matrix, solve_6x6};

pub const BAND: f64 = 2.0;
pub const FK_PASSES: usize = 3;
pub const FK_TOL: f64 = 1e-8;
const DOWN: [f64; LEGS] = [0.0, 0.0, -1.0, 0.0, 0.0, 0.0];

/// Static crank torque holding a unit downward force at plate center.
pub fn static_load(
    ik: &CrankIK,
    pose: &[f64; LEGS],
    q: Option<&[f64; LEGS]>,
) -> Result<[f64; LEGS], KinError> {
    let q_val = match q {
        Some(v) => *v,
        None => ik.solve(pose, None, None)?,
    };
    let r = rpy_matrix(pose[3], pose[4], pose[5]);
    let o = [
        ik.center[0] + pose[0],
        ik.center[1] + pose[1],
        ik.center[2] + pose[2],
    ];
    let mut mat = [[0.0; LEGS]; LEGS];
    let mut n_arr = [[0.0; 3]; LEGS];
    let mut arm_arr = [[0.0; 3]; LEGS];
    for (i, leg) in ik.legs.iter().enumerate() {
        let d = [
            leg.upper[0] - ik.center[0],
            leg.upper[1] - ik.center[1],
            leg.upper[2] - ik.center[2],
        ];
        let u = [
            r[0] * d[0] + r[1] * d[1] + r[2] * d[2] + o[0],
            r[3] * d[0] + r[4] * d[1] + r[5] * d[2] + o[1],
            r[6] * d[0] + r[7] * d[1] + r[8] * d[2] + o[2],
        ];
        let (sq, cq) = q_val[i].sin_cos();
        let arm = [
            leg.c * (cq * leg.e1[0] + sq * leg.e2[0]),
            leg.c * (cq * leg.e1[1] + sq * leg.e2[1]),
            leg.c * (cq * leg.e1[2] + sq * leg.e2[2]),
        ];
        let raw_n = [
            u[0] - leg.pivot[0] - arm[0],
            u[1] - leg.pivot[1] - arm[1],
            u[2] - leg.pivot[2] - arm[2],
        ];
        let len = norm3(raw_n);
        if len <= 0.0 || !len.is_finite() {
            return Err(KinError("zero rod length in static load".to_string()));
        }
        let n = [raw_n[0] / len, raw_n[1] / len, raw_n[2] / len];
        let r_plate = [u[0] - o[0], u[1] - o[1], u[2] - o[2]];
        let mom = cross3(r_plate, n);
        mat[0][i] = n[0];
        mat[1][i] = n[1];
        mat[2][i] = n[2];
        mat[3][i] = mom[0];
        mat[4][i] = mom[1];
        mat[5][i] = mom[2];
        n_arr[i] = n;
        arm_arr[i] = arm;
    }
    let Some(s) = solve_6x6(mat, DOWN) else {
        return Err(KinError("singular pose in static load".to_string()));
    };
    let mut out = [0.0; LEGS];
    for i in 0..LEGS {
        out[i] = s[i] * dot3(n_arr[i], cross3(ik.legs[i].w, arm_arr[i]));
    }
    Ok(out)
}

#[derive(Debug, Clone, Copy, PartialEq)]
pub struct LashIK {
    pub geo: CrankIK,
    pub beta: [f64; LEGS],
}

impl LashIK {
    pub fn new(geo: CrankIK, beta: [f64; LEGS]) -> Self {
        Self { geo, beta }
    }

    pub fn offset(
        &self,
        pose: &[f64; LEGS],
        q: Option<&[f64; LEGS]>,
    ) -> Result<[f64; LEGS], KinError> {
        let ld = static_load(&self.geo, pose, q)?;
        let mut off = [0.0; LEGS];
        for i in 0..LEGS {
            off[i] = 0.5 * self.beta[i] * (ld[i] / BAND).tanh();
        }
        Ok(off)
    }

    pub fn reach(
        &self,
        pose: &[f64; LEGS],
        prev: Option<&[f64; LEGS]>,
        branch: Option<&[u8; LEGS]>,
    ) -> ([f64; LEGS], [bool; LEGS]) {
        let (q, ok) = self.geo.reach(pose, prev, branch);
        if !ok.iter().all(|&b| b) {
            return (q, [false; LEGS]);
        }
        match self.offset(pose, Some(&q)) {
            Ok(off) => {
                let mut enc = [0.0; LEGS];
                for i in 0..LEGS {
                    enc[i] = q[i] - off[i];
                }
                (enc, ok)
            }
            Err(_) => (q, [false; LEGS]),
        }
    }

    pub fn forward(&self, q: &[f64; LEGS], guess: &[f64; LEGS]) -> Result<[f64; LEGS], KinError> {
        let mut x = *guess;
        for _ in 0..FK_PASSES {
            let off = self.offset(&x, None)?;
            let mut q_crank = [0.0; LEGS];
            for i in 0..LEGS {
                q_crank[i] = q[i] + off[i];
            }
            x = self
                .geo
                .forward(&q_crank, &x, DEFAULT_FK_TOL, DEFAULT_FK_ITERS)?;
        }
        let (enc, ok) = self.reach(&x, None, None);
        if !ok.iter().all(|&b| b) {
            return Err(KinError("backlash FK pose unreachable".to_string()));
        }
        let mut worst = 0.0f64;
        for i in 0..LEGS {
            let e = (enc[i] - q[i]).abs();
            if e > worst || e.is_nan() {
                worst = e;
            }
        }
        if worst <= FK_TOL {
            Ok(x)
        } else {
            Err(KinError(
                "backlash FK residual exceeded tolerance".to_string(),
            ))
        }
    }
}
