//! Closed-form crank inverse kinematics, analytic Jacobian, and Newton FK.
//! Matches `kin/crank.py` and `kin/crankkernel.py`, zero heap allocations.

use std::fmt;

use crate::LEGS;

use super::rot::{DEG, cross3, dot3, norm3, rpy_matrix, solve_6x6, wrap};

pub const ZERO_POSE: [f64; LEGS] = [0.0; LEGS];
pub const SAME_POSE: f64 = 1e-3;
pub const DEFAULT_FK_TOL: f64 = 1e-10;
pub const DEFAULT_FK_ITERS: usize = 12;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct KinError(pub &'static str);

impl fmt::Display for KinError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(self.0)
    }
}

impl std::error::Error for KinError {}

/// Derived geometric parameters of one RUS leg (matches `CrankIK._K` row).
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct LegGeom {
    pub upper: [f64; 3],
    pub pivot: [f64; 3],
    pub e1: [f64; 3],
    pub e2: [f64; 3],
    pub w: [f64; 3],
    pub c: f64,
    pub rod: f64,
}

impl LegGeom {
    /// Construct from raw rig leg vectors (same derivation as `CrankIK.__init__`).
    pub fn from_rig_points(
        joint_point: [f64; 3],
        joint_dir: [f64; 3],
        lower: [f64; 3],
        upper_local: [f64; 3],
        mount_r: [f64; 9],
        mount_t: [f64; 3],
    ) -> Result<Self, KinError> {
        let wn = norm3(joint_dir);
        if wn <= 0.0 || !wn.is_finite() {
            return Err(KinError("zero joint axis"));
        }
        let w = [joint_dir[0] / wn, joint_dir[1] / wn, joint_dir[2] / wn];
        let diff = [
            lower[0] - joint_point[0],
            lower[1] - joint_point[1],
            lower[2] - joint_point[2],
        ];
        let proj = dot3(diff, w);
        let pivot = [
            joint_point[0] + w[0] * proj,
            joint_point[1] + w[1] * proj,
            joint_point[2] + w[2] * proj,
        ];
        let r0 = [
            lower[0] - pivot[0],
            lower[1] - pivot[1],
            lower[2] - pivot[2],
        ];
        let c = norm3(r0);
        if c <= 0.0 || !c.is_finite() {
            return Err(KinError("zero crank radius"));
        }
        let e1 = [r0[0] / c, r0[1] / c, r0[2] / c];
        let e2 = cross3(w, e1);
        let rod = norm3([
            upper_local[0] - lower[0],
            upper_local[1] - lower[1],
            upper_local[2] - lower[2],
        ]);
        let upper = [
            mount_r[0] * upper_local[0]
                + mount_r[1] * upper_local[1]
                + mount_r[2] * upper_local[2]
                + mount_t[0],
            mount_r[3] * upper_local[0]
                + mount_r[4] * upper_local[1]
                + mount_r[5] * upper_local[2]
                + mount_t[1],
            mount_r[6] * upper_local[0]
                + mount_r[7] * upper_local[1]
                + mount_r[8] * upper_local[2]
                + mount_t[2],
        ];
        Ok(Self {
            upper,
            pivot,
            e1,
            e2,
            w,
            c,
            rod,
        })
    }
}

#[derive(Debug, Clone, Copy, PartialEq)]
pub struct CrankIK {
    pub center: [f64; 3],
    pub legs: [LegGeom; LEGS],
    pub branch: [u8; LEGS],
}

#[inline]
fn rx(s: f64, c: f64, v: [f64; 3]) -> [f64; 3] {
    [v[0], c * v[1] - s * v[2], s * v[1] + c * v[2]]
}

#[inline]
fn ry(s: f64, c: f64, v: [f64; 3]) -> [f64; 3] {
    [c * v[0] + s * v[2], v[1], -s * v[0] + c * v[2]]
}

#[inline]
fn rz(s: f64, c: f64, v: [f64; 3]) -> [f64; 3] {
    [c * v[0] - s * v[1], s * v[0] + c * v[1], v[2]]
}

impl CrankIK {
    pub fn new(center: [f64; 3], legs: [LegGeom; LEGS]) -> Self {
        let mut ik = Self {
            center,
            legs,
            branch: [0; LEGS],
        };
        let (cand, _) = ik.candidates(&ZERO_POSE);
        for i in 0..LEGS {
            ik.branch[i] = u8::from(cand[1][i].abs() < cand[0][i].abs());
        }
        ik
    }

    /// Two candidate crank angles `[base - d, base + d]` and reachability per leg.
    pub fn candidates(&self, pose: &[f64; LEGS]) -> ([[f64; LEGS]; 2], [bool; LEGS]) {
        let r = rpy_matrix(pose[3], pose[4], pose[5]);
        let c = self.center;
        let t0 = (c[0] - ((r[0] * c[0] + r[1] * c[1]) + r[2] * c[2])) + pose[0];
        let t1 = (c[1] - ((r[3] * c[0] + r[4] * c[1]) + r[5] * c[2])) + pose[1];
        let t2 = (c[2] - ((r[6] * c[0] + r[7] * c[1]) + r[8] * c[2])) + pose[2];

        let mut cand = [[0.0; LEGS]; 2];
        let mut ok = [false; LEGS];
        for (i, leg) in self.legs.iter().enumerate() {
            let [w0, w1, w2] = leg.upper;
            let u0 = (w2.mul_add(r[2], w1.mul_add(r[1], w0 * r[0])) + t0) - leg.pivot[0];
            let u1 = (w2.mul_add(r[5], w1.mul_add(r[4], w0 * r[3])) + t1) - leg.pivot[1];
            let u2 = (w2.mul_add(r[8], w1.mul_add(r[7], w0 * r[6])) + t2) - leg.pivot[2];
            let a = u2.mul_add(leg.e1[2], u0 * leg.e1[0]) + u1 * leg.e1[1];
            let b = u2.mul_add(leg.e2[2], u0 * leg.e2[0]) + u1 * leg.e2[1];
            let h = a.hypot(b);
            let kk = ((u2.mul_add(u2, u0 * u0) + u1 * u1 + leg.c * leg.c) - leg.rod * leg.rod)
                / (2.0 * leg.c);
            ok[i] = kk.abs() <= h;
            let v = (kk / h).clamp(-1.0, 1.0);
            let base = b.atan2(a);
            let d = v.acos();
            cand[0][i] = wrap(base - d);
            cand[1][i] = wrap(base + d);
        }
        (cand, ok)
    }

    pub fn reach(
        &self,
        pose: &[f64; LEGS],
        prev: Option<&[f64; LEGS]>,
        branch: Option<&[u8; LEGS]>,
    ) -> ([f64; LEGS], [bool; LEGS]) {
        let sel = branch.unwrap_or(&self.branch);
        let (cand, ok) = self.candidates(pose);
        let mut q = [f64::NAN; LEGS];
        for i in 0..LEGS {
            q[i] = if ok[i] {
                cand[usize::from(sel[i] & 1)][i]
            } else if let Some(p) = prev {
                p[i]
            } else {
                f64::NAN
            };
        }
        (q, ok)
    }

    /// Whether the crank model reaches `pose`: every leg's flag from `reach`, the one the engine's `command_pose` reads.
    pub fn reachable(&self, pose: &[f64; LEGS]) -> bool {
        self.reach(pose, None, None).1.iter().all(|&b| b)
    }

    /// The first pose in `poses` the crank model cannot reach. A non-finite pose is not a reach question: it is left to the trajectory store's refusal.
    pub fn first_unreachable(&self, poses: &[[f64; LEGS]]) -> Option<usize> {
        poses
            .iter()
            .position(|p| p.iter().all(|v| v.is_finite()) && !self.reachable(p))
    }

    pub fn solve(
        &self,
        pose: &[f64; LEGS],
        prev: Option<&[f64; LEGS]>,
        branch: Option<&[u8; LEGS]>,
    ) -> Result<[f64; LEGS], KinError> {
        let (q, ok) = self.reach(pose, prev, branch);
        if ok.iter().all(|&b| b) {
            Ok(q)
        } else {
            Err(KinError("pose out of reach"))
        }
    }

    /// Analytic Jacobian `dq/dx` (6x6, rad per mm/deg).
    pub fn jacobian(
        &self,
        pose: &[f64; LEGS],
        branch: Option<&[u8; LEGS]>,
    ) -> Option<[[f64; LEGS]; LEGS]> {
        let sel = branch.unwrap_or(&self.branch);
        let (cand, ok) = self.candidates(pose);
        if !ok.iter().all(|&b| b) {
            return None;
        }
        let (sr, cr) = (pose[3] * DEG).sin_cos();
        let (sp, cp) = (pose[4] * DEG).sin_cos();
        let (sy, cy) = (pose[5] * DEG).sin_cos();
        let mut j = [[0.0; LEGS]; LEGS];
        for (i, leg) in self.legs.iter().enumerate() {
            let d = [
                leg.upper[0] - self.center[0],
                leg.upper[1] - self.center[1],
                leg.upper[2] - self.center[2],
            ];
            let e = rx(sr, cr, d);
            let f = ry(sp, cp, e);
            let r_d = rz(sy, cy, f);
            let a_r = ry(sp, cp, [0.0, -sr * d[1] - cr * d[2], cr * d[1] - sr * d[2]]);
            let gr = rz(sy, cy, a_r);
            let gp = rz(
                sy,
                cy,
                [-sp * e[0] + cp * e[2], 0.0, -cp * e[0] - sp * e[2]],
            );
            let gy = [-sy * f[0] - cy * f[1], cy * f[0] - sy * f[1], 0.0];
            let u = [
                r_d[0] + self.center[0] + pose[0] - leg.pivot[0],
                r_d[1] + self.center[1] + pose[1] - leg.pivot[1],
                r_d[2] + self.center[2] + pose[2] - leg.pivot[2],
            ];
            let a = dot3(u, leg.e1);
            let b = dot3(u, leg.e2);
            let th = cand[usize::from(sel[i] & 1)][i];
            let (st, ct) = th.sin_cos();
            let g = [
                ct * leg.e1[0] + st * leg.e2[0] - u[0] / leg.c,
                ct * leg.e1[1] + st * leg.e2[1] - u[1] / leg.c,
                ct * leg.e1[2] + st * leg.e2[2] - u[2] / leg.c,
            ];
            let gth = -a * st + b * ct;
            if !gth.is_finite() || gth.abs() < 1e-14 {
                return None;
            }
            j[i][0] = -g[0] / gth;
            j[i][1] = -g[1] / gth;
            j[i][2] = -g[2] / gth;
            j[i][3] = -DEG * dot3(gr, g) / gth;
            j[i][4] = -DEG * dot3(gp, g) / gth;
            j[i][5] = -DEG * dot3(gy, g) / gth;
        }
        Some(j)
    }

    pub fn forward(
        &self,
        q: &[f64; LEGS],
        guess: &[f64; LEGS],
        tol: f64,
        iters: usize,
    ) -> Result<[f64; LEGS], KinError> {
        let mut x = *guess;
        for _ in 0..iters {
            let (cand, ok) = self.candidates(&x);
            if !ok.iter().all(|&b| b) {
                return Err(KinError("FK iterate left workspace"));
            }
            let mut err = [0.0; LEGS];
            let mut max_err = 0.0f64;
            for i in 0..LEGS {
                err[i] = wrap(q[i] - cand[usize::from(self.branch[i] & 1)][i]);
                let v = err[i].abs();
                if v > max_err || v.is_nan() {
                    max_err = v;
                }
            }
            if max_err < tol {
                return Ok(x);
            }
            let Some(j) = self.jacobian(&x, None) else {
                return Err(KinError("FK Jacobian singular"));
            };
            let Some(dx) = solve_6x6(j, err) else {
                return Err(KinError("FK linear solve failed"));
            };
            for i in 0..LEGS {
                x[i] += dx[i];
            }
        }
        Err(KinError("FK did not converge"))
    }

    /// Unique FK across multiple starting guesses (rejects assembly-mode ambiguity).
    pub fn forward_unique(
        &self,
        q: &[f64; LEGS],
        starts: &[[f64; LEGS]],
    ) -> Result<[f64; LEGS], KinError> {
        let mut found: Option<[f64; LEGS]> = None;
        for start in starts {
            let Ok(pose) = self.forward(q, start, DEFAULT_FK_TOL, DEFAULT_FK_ITERS) else {
                continue;
            };
            if let Some(first) = found {
                let mut diff = 0.0f64;
                for i in 0..LEGS {
                    diff = diff.max((pose[i] - first[i]).abs());
                }
                if diff > SAME_POSE {
                    return Err(KinError("FK is ambiguous: two assembly modes close q"));
                }
            } else {
                found = Some(pose);
            }
        }
        found.ok_or(KinError("FK did not converge from any start"))
    }

    /// Damped Newton search allowing legs on their alternate (folded) branch.
    pub fn folded(
        &self,
        q: &[f64; LEGS],
        guesses: &[[f64; LEGS]],
        tol: f64,
        steps: usize,
    ) -> Option<([f64; LEGS], [bool; LEGS])> {
        for guess in guesses {
            let mut x = *guess;
            for _ in 0..steps {
                let (cands, ok) = self.candidates(&x);
                if !ok.iter().all(|&b| b) {
                    break;
                }
                let mut branch = [0u8; LEGS];
                let mut max_err = 0.0f64;
                for i in 0..LEGS {
                    let e0 = wrap(cands[0][i] - q[i]).abs();
                    let e1 = wrap(cands[1][i] - q[i]).abs();
                    branch[i] = u8::from(e1 < e0);
                    let e = wrap(q[i] - cands[usize::from(branch[i])][i]).abs();
                    if e > max_err || e.is_nan() {
                        max_err = e;
                    }
                }
                if max_err < tol {
                    let mut off = [false; LEGS];
                    let mut any_off = false;
                    for i in 0..LEGS {
                        off[i] = branch[i] != (self.branch[i] & 1);
                        any_off |= off[i];
                    }
                    return if any_off { Some((x, off)) } else { None };
                }
                let Some(next) = self.damped_step(q, &x, &branch) else {
                    break;
                };
                x = next;
            }
        }
        None
    }

    fn damped_step(
        &self,
        q: &[f64; LEGS],
        x: &[f64; LEGS],
        branch: &[u8; LEGS],
    ) -> Option<[f64; LEGS]> {
        let j = self.jacobian(x, Some(branch))?;
        let cur = self.solve(x, Some(q), Some(branch)).ok()?;
        let mut rhs = [0.0; LEGS];
        for i in 0..LEGS {
            rhs[i] = wrap(q[i] - cur[i]);
        }
        let mut dx = solve_6x6(j, rhs)?;
        for _ in 0..8 {
            let mut cand = [0.0; LEGS];
            for i in 0..LEGS {
                cand[i] = x[i] + dx[i];
            }
            if self.solve(&cand, Some(q), Some(branch)).is_ok() {
                return Some(cand);
            }
            for v in &mut dx {
                *v *= 0.5;
            }
        }
        None
    }
}
