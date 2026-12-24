//! The certified tilt cone as the pose filter moves in it (`control/cone.py`): every pose of the plate turned about the ball's pivot, from level to
//! the certified cap, at any azimuth. The host certifies it as one region, so any path inside it is certified, not only the chords between the targets.
//! That the filter's path stays inside is not given by this (`Tube::goes_straight`).
//!
//! The coordinates. The filter's `coords` of a pose are its angles, and where the plate would stand with those angles taken out about the pivot:
//! `xyz - (c - R c)`. In them the cone is `xyz = home`, yaw 0 and (roll, pitch) in the tilt disk. A target of the cone moves roll and pitch alone, so a
//! filter that runs in them has the cone's translation at its own tilt exactly: it is derived, never tracked. Only its tilt can leave the cone, past the cap. (In pose coordinates the filter
//! follows the translation axis by axis, and on two REAL balance streams left the cone by 2.36 and 1.89 mm, past the certificate's ball.)
//!
//! The metric. Two poses `coords` apart by `(d, angle)` stand at most `|d| + |(Ra - Rb) c| <= |d| + |c| angle` mm apart, so `RHO + |c|` mm per radian in
//! these coordinates bounds the ball metric of the poses themselves (`tube.rs`): what is within `E_MM` here is within the certificate's ball there. The
//! chord between two consecutive targets off the cone (the way home before a balance) is certified straight in the pose and straight here in the
//! coordinates; the two part by at most `|c| angle^2 / 8`, 0.01 mm for the 1.6 deg a target can move the plate in 8 ms.

use crate::LEGS;
use crate::kin::rot::{DEG, rpy_matrix};

use super::crank_check::CrankMap;
use super::tube::{RHO_MM_RAD, ball_dist_at};

type Pose = [f64; LEGS];

/// The cone about `pivot` (mm, in the plate's frame) at the level pose `home` (mm), tilts up to `cap_deg`.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct TiltRegion {
    home: [f64; 3],
    pivot: [f64; 3],
    cap_deg: f64,
}

impl TiltRegion {
    /// `None`: not a cone (a number that is not finite, or a cap outside (0, 90) deg).
    pub fn new(home: [f64; 3], pivot: [f64; 3], cap_deg: f64) -> Option<Self> {
        let finite = home.iter().chain(&pivot).all(|v| v.is_finite());
        (finite && cap_deg > 0.0 && cap_deg < 90.0).then_some(Self {
            home,
            pivot,
            cap_deg,
        })
    }

    /// How far a turn by `p`'s angles about the pivot moves the plate's centre: `c - R c`.
    fn shift(&self, p: &Pose) -> [f64; 3] {
        let (r, c) = (rpy_matrix(p[3], p[4], p[5]), &self.pivot);
        std::array::from_fn(|i| {
            c[i] - (r[3 * i] * c[0] + r[3 * i + 1] * c[1] + r[3 * i + 2] * c[2])
        })
    }

    pub(super) fn coords(&self, pose: &Pose) -> Pose {
        let s = self.shift(pose);
        std::array::from_fn(|i| if i < 3 { pose[i] - s[i] } else { pose[i] })
    }

    pub(super) fn pose(&self, coords: &Pose) -> Pose {
        let s = self.shift(coords);
        std::array::from_fn(|i| if i < 3 { coords[i] + s[i] } else { coords[i] })
    }

    /// mm per radian in these coordinates (the module's note).
    pub(super) fn rho(&self) -> f64 {
        RHO_MM_RAD + self.pivot.iter().map(|v| v * v).sum::<f64>().sqrt()
    }

    /// The pose of the cone (in its coordinates) at `x`'s own tilt, or at the cap toward `x`'s tilt where `x` leans past it.
    pub(super) fn nearest(&self, x: &Pose) -> Pose {
        let (mut roll, mut pitch) = (x[3], x[4]);
        // (the lean along a ray of (roll, pitch) is linear but for a third-order term, so scaling by the ratio converges in a few steps)
        for _ in 0..CAP_STEPS {
            let lean = lean_deg(roll, pitch);
            if lean <= self.cap_deg {
                break;
            }
            roll *= self.cap_deg / lean;
            pitch *= self.cap_deg / lean;
        }
        [self.home[0], self.home[1], self.home[2], roll, pitch, 0.0]
    }

    /// How far `x` (coordinates) stands from the cone, mm: an upper bound of the ball metric's distance between the poses.
    pub fn dist(&self, x: &Pose) -> f64 {
        ball_dist_at(x, &self.nearest(x), self.rho())
    }
}

const CAP_STEPS: usize = 8;

/// The angle of the plate's normal from vertical (deg), `kin/tilt.py` `lean`.
fn lean_deg(roll: f64, pitch: f64) -> f64 {
    ((roll * DEG).cos() * (pitch * DEG).cos())
        .clamp(-1.0, 1.0)
        .acos()
        / DEG
}

/// The kinematics as the filter in a region's coordinates asks it: the cranks of the pose the coordinates stand for.
pub(super) struct InRegion<'a> {
    pub ik: &'a dyn CrankMap,
    pub region: &'a TiltRegion,
}

impl CrankMap for InRegion<'_> {
    fn cranks(&self, coords: &Pose) -> Option<Pose> {
        self.ik.cranks(&self.region.pose(coords))
    }
}

#[cfg(test)]
#[allow(clippy::unwrap_used)]
mod tests {
    use super::super::tube::ball_dist;
    use super::*;

    const HOME: [f64; 3] = [0.0, 0.0, 32.5];
    const PIVOT: [f64; 3] = [0.0, 0.0, 94.925];

    /// What is no cone is no region: a cap outside (0, 90) deg, or a number that is not finite.
    #[test]
    fn what_is_no_cone_is_no_region() {
        assert!(TiltRegion::new(HOME, PIVOT, 21.2).is_some());
        for cap in [0.0, -5.0, 90.0, 180.0, f64::NAN, f64::INFINITY] {
            assert!(TiltRegion::new(HOME, PIVOT, cap).is_none(), "cap {cap}");
        }
        for bad in [f64::NAN, f64::INFINITY] {
            assert!(TiltRegion::new([0.0, bad, 32.5], PIVOT, 21.2).is_none());
            assert!(TiltRegion::new(HOME, [bad, 0.0, 94.925], 21.2).is_none());
        }
    }

    /// Past the cap the nearest pose of the cone is the one at the cap toward the same azimuth, and the distance told is no less than the ball metric's to it.
    #[test]
    fn a_tilt_past_the_cap_is_measured_with_the_way_it_moves_the_plate() {
        let region = TiltRegion::new(HOME, PIVOT, 21.2).unwrap();
        let at = |roll: f64| [HOME[0], HOME[1], HOME[2], roll, 0.0, 0.0];
        for over in [0.1, 0.5, 1.0, 3.0] {
            let (past, cap) = (at(21.2 + over), at(21.2));
            let (said, is) = (
                region.dist(&past),
                ball_dist(&region.pose(&past), &region.pose(&cap)),
            );
            assert!(
                said >= is - 1e-4,
                "{over} deg past the cap: {is} mm away, said {said}"
            );
        }
    }

    /// The crank check asks for the cranks of the pose the coordinates stand for.
    #[test]
    fn the_kinematics_are_asked_for_the_pose_of_the_coordinates() {
        struct Told;
        impl CrankMap for Told {
            fn cranks(&self, pose: &Pose) -> Option<Pose> {
                Some(*pose)
            }
        }
        let region = TiltRegion::new(HOME, PIVOT, 21.2).unwrap();
        let x = [0.3, -0.2, 32.5, 12.0, -9.0, 0.0];
        let map = InRegion {
            ik: &Told,
            region: &region,
        };
        assert_eq!(map.cranks(&x), Some(region.pose(&x)));
        assert!(
            ball_dist(&x, &region.pose(&x)) > 1.0,
            "premise: the two differ"
        );
    }
}
