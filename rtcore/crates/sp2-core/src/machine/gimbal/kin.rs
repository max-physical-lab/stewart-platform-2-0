//! Axis angles are the pose: `q = pose` in radians, inside the travel the rig gives.

use crate::AXES;
use crate::safety::turnjump::v_max_rad_s;

use super::FILTER_A_MAX;

/// The farthest from zero a rig may let each axis travel (deg). The wire carries angles as f32: its rounding grows with the angle and reads as
/// acceleration on the board, so each budget (`q_max_rad`) is planned for this much.
/// The axes have no stop and turn endlessly, but a target is an f32 on the wire, so the way to turn further is to re-centre by whole output turns (ORIGIN) while idle.
pub const TRAVEL_DEG: [f64; AXES] = [360.0, 360.0];

/// Room (deg) for a pose that went to radians and back.
const ROUND_DEG: f64 = 1e-9;

#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Kinematics {
    lo: [f64; AXES],
    hi: [f64; AXES],
}

impl Kinematics {
    /// The travel `lo..hi` (deg) of each axis. Zero is inside it; no span is longer than a move may take to reach the drive's top speed
    /// (`v^2 / a`: accelerating half of it and braking half), for the pose filter has no speed limit of its own.
    pub fn new(lo: [f64; AXES], hi: [f64; AXES]) -> Result<Self, String> {
        for i in 0..AXES {
            if !(lo[i] >= -TRAVEL_DEG[i] && lo[i] <= 0.0 && hi[i] >= 0.0 && hi[i] <= TRAVEL_DEG[i])
            {
                return Err(format!(
                    "axis {i}: travel {}..{} deg must hold 0 and stay within +-{}",
                    lo[i], hi[i], TRAVEL_DEG[i]
                ));
            }
            let v = v_max_rad_s(i).to_degrees();
            let longest = v * v / FILTER_A_MAX[i];
            if !(hi[i] > lo[i] && hi[i] - lo[i] <= longest) {
                return Err(format!(
                    "axis {i}: a travel of {} deg is empty or longer than the {longest:.0} deg its top speed allows",
                    hi[i] - lo[i]
                ));
            }
        }
        Ok(Self { lo, hi })
    }

    pub fn travel(&self) -> ([f64; AXES], [f64; AXES]) {
        (self.lo, self.hi)
    }

    /// The angles of `pose`, and which axes may be sent there. An axis found outside its travel (`prev`, the angles it is at) may be
    /// commanded anywhere between there and the travel: back in, never farther out.
    pub fn reach(
        &self,
        pose: &[f64; AXES],
        prev: Option<&[f64; AXES]>,
        _branch: Option<&[u8; AXES]>,
    ) -> ([f64; AXES], [bool; AXES]) {
        let ok = core::array::from_fn(|i| {
            let (mut lo, mut hi) = (self.lo[i], self.hi[i]);
            if let Some(at) = prev.map(|q| q[i].to_degrees()) {
                (lo, hi) = (lo.min(at), hi.max(at));
            }
            pose[i] >= lo - ROUND_DEG && pose[i] <= hi + ROUND_DEG
        });
        (pose.map(f64::to_radians), ok)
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
            .ok_or("outside the axis travel")
    }

    /// The pose of the angles `q`, wherever they are: an axis outside its travel is still somewhere.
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
        self.reach(pose, None, None).1.iter().all(|&b| b)
    }

    /// The first pose in `poses` outside the travel. A non-finite pose is the trajectory store's to refuse.
    pub fn first_unreachable(&self, poses: &[[f64; AXES]]) -> Option<usize> {
        poses
            .iter()
            .position(|p| p.iter().all(|v| v.is_finite()) && !self.reachable(p))
    }

    /// The way from one axis angle to another: an axis counts its turns.
    pub fn gap(difference: f64) -> f64 {
        difference
    }
}
