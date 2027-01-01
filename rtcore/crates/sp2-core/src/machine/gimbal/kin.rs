//! Axis angles are the pose: `q = pose` in radians. Both axes turn without limit, so there is no travel and no shortest way: an angle is
//! the total turned, and a target is taken as the trajectory or the stream says it.

use crate::AXES;

#[derive(Debug, Clone, Copy, PartialEq, Default)]
pub struct Kinematics;

impl Kinematics {
    /// The angles of `pose`, and which axes may be sent there: any finite one.
    pub fn reach(
        &self,
        pose: &[f64; AXES],
        _prev: Option<&[f64; AXES]>,
        _branch: Option<&[u8; AXES]>,
    ) -> ([f64; AXES], [bool; AXES]) {
        (pose.map(f64::to_radians), pose.map(f64::is_finite))
    }

    pub fn solve(
        &self,
        pose: &[f64; AXES],
        prev: Option<&[f64; AXES]>,
        branch: Option<&[u8; AXES]>,
    ) -> Result<[f64; AXES], &'static str> {
        let (q, ok) = self.reach(pose, prev, branch);
        ok.iter()
            .all(|&b| b)
            .then_some(q)
            .ok_or("an axis angle is not finite")
    }

    pub fn forward(
        &self,
        q: &[f64; AXES],
        _guess: &[f64; AXES],
        _tol: f64,
        _iters: usize,
    ) -> Result<[f64; AXES], &'static str> {
        q.iter()
            .all(|v| v.is_finite())
            .then(|| q.map(f64::to_degrees))
            .ok_or("an axis angle is not finite")
    }

    pub fn closes(&self, q: &[f64; AXES], _guess: &[f64; AXES]) -> bool {
        q.iter().all(|v| v.is_finite())
    }

    pub fn reachable(&self, pose: &[f64; AXES]) -> bool {
        pose.iter().all(|v| v.is_finite())
    }

    /// A non-finite pose is the trajectory store's to refuse.
    pub fn first_unreachable(&self, _poses: &[[f64; AXES]]) -> Option<usize> {
        None
    }

    /// The way from one axis angle to another: an axis counts its turns.
    pub fn gap(difference: f64) -> f64 {
        difference
    }
}
