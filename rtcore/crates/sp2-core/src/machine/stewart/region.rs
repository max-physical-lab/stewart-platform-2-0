//! The certified tilt cone as the pose filter moves in it (`control/cone.py`): every pose of the plate turned about the ball's pivot, from level to
//! the certified cap, at any azimuth. The host certifies it as one region, so any path inside it is certified, not only the chords between the targets.
//! The filter's own path is kept inside by the tube and the crank check (`Tube::in_region`, `PoseFilter::straight_stop`).
//!
//! The coordinates. The filter's `coords` of a pose are its angles, and where the plate would stand with those angles taken out about the pivot:
//! `xyz - (c - R c)`. In them the cone is `xyz = home`, yaw 0 and (roll, pitch) in the tilt disk. A target of the cone moves roll and pitch alone, so a
//! filter that runs in them has the cone's translation at its own tilt exactly: it is derived, never tracked. Only its tilt can leave the cone, past the cap. (In pose coordinates the filter
//! follows the translation axis by axis, and on two REAL balance streams left the cone by 2.36 and 1.89 mm, past the certificate's ball.)
//!
//! The metric. Two poses `coords` apart by `(d, angle)` stand at most `|d| + |(Ra - Rb) c| <= |d| + |c| angle` mm apart, so `RHO + |c|` mm per radian in
//! these coordinates bounds the ball metric of the poses themselves (`tube.rs`): what is this far from the cone here is no farther there. What is certified is
//! the cone itself (`certify_cone`, `own=False`: each pose of it lies in some certified ball), not the poses round it: how far the filter goes from it is
//! bounded (`Tube::in_region`), not certified. The chord between two consecutive targets off the cone (the way home before a balance) is certified straight
//! in the pose and straight here in the coordinates; the two part by at most `|c| angle^2 / 8`, 0.01 mm for the 1.6 deg a target can move the plate in 8 ms.

use super::kin::rot::{DEG, rpy_matrix};
use crate::AXES;

use super::tube::{RHO_MM_RAD, ball_dist_at};
use crate::engine::crank_check::CrankMap;

type Pose = [f64; AXES];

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

    pub(crate) fn coords(&self, pose: &Pose) -> Pose {
        let s = self.shift(pose);
        std::array::from_fn(|i| if i < 3 { pose[i] - s[i] } else { pose[i] })
    }

    pub(crate) fn pose(&self, coords: &Pose) -> Pose {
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

    /// What each coordinate's acceleration costs of a crank's (deg per mm, deg per deg): the most any one crank turns per unit of it at a pose of the cone,
    /// read by differences at level and round the cap, where the gains of a tilt are greatest, and `CURVATURE` over that. `None`: the cranks do not reach
    /// one of those poses.
    pub(super) fn gains(&self, ik: &dyn CrankMap) -> Option<Pose> {
        let map = InRegion {
            ik,
            region: self,
            free: false,
        };
        let round = (0..GAIN_AZIMUTHS).map(|k| {
            let turn = f64::from(k) / f64::from(GAIN_AZIMUTHS) * std::f64::consts::TAU;
            (self.cap_deg * turn.cos(), self.cap_deg * turn.sin())
        });
        let mut gains = [0.0f64; AXES];
        for (roll, pitch) in std::iter::once((0.0, 0.0)).chain(round) {
            let x = self.nearest(&[0.0, 0.0, 0.0, roll, pitch, 0.0]);
            let q = map.cranks(&x)?;
            for (axis, gain) in gains.iter_mut().enumerate() {
                let mut by = x;
                by[axis] += GAIN_STEP;
                let turned = map.cranks(&by)?;
                for (a, b) in q.iter().zip(&turned) {
                    *gain = gain.max((b - a).abs() / DEG / GAIN_STEP);
                }
            }
        }
        Some(gains.map(|turned| CURVATURE * turned))
    }

    /// How far `x` (coordinates) stands from the cone, mm: an upper bound of the ball metric's distance between the poses.
    pub fn dist(&self, x: &Pose) -> f64 {
        ball_dist_at(x, &self.nearest(x), self.rho())
    }
}

const CAP_STEPS: usize = 8;
/// Where round the cap `gains` reads the kinematics, and by what step (mm, deg).
const GAIN_AZIMUTHS: u32 = 24;
const GAIN_STEP: f64 = 1e-3;
/// Room for what the cranks' own curvature accelerates them on top of what the gains give, at the greatest speed, `V_G`. It is enough for a straight stop in
/// the cone of each ball there is, from up to `AIM_MM` past its cap (`a_straight_stop_stays_within_the_budget_all_the_way`), not for any cone.
const CURVATURE: f64 = 1.03;

/// The angle of the plate's normal from vertical (deg), `kin/tilt.py` `lean`.
fn lean_deg(roll: f64, pitch: f64) -> f64 {
    ((roll * DEG).cos() * (pitch * DEG).cos())
        .clamp(-1.0, 1.0)
        .acos()
        / DEG
}

/// The kinematics as the filter in a region's coordinates asks it: the cranks of the pose the coordinates stand for, and how far they are from the region
/// while the filter is free in it (`free`).
pub(super) struct InRegion<'a> {
    pub ik: &'a dyn CrankMap,
    pub region: &'a TiltRegion,
    pub free: bool,
}

impl CrankMap for InRegion<'_> {
    fn cranks(&self, coords: &Pose) -> Option<Pose> {
        self.ik.cranks(&self.region.pose(coords))
    }

    fn off_region(&self, coords: &Pose) -> Option<f64> {
        self.free.then(|| self.region.dist(coords))
    }
}

#[cfg(all(test, machine = "stewart"))]
#[allow(clippy::unwrap_used)]
mod tests {
    use super::*;
    use crate::engine::pose_filter::PoseFilter;
    use crate::machine::stewart::kin::{CrankIK, LegGeom};
    use crate::machine::stewart::tube::{AIM_MM, ball_dist};
    use crate::tag_grid::{A_G, V_G};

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

    /// The angle from vertical (deg) of the normal of a plate turned by (roll, pitch), read off the turn itself.
    fn normal_off(roll: f64, pitch: f64) -> f64 {
        rpy_matrix(roll, pitch, 0.0)[8].clamp(-1.0, 1.0).acos() / DEG
    }

    #[test]
    fn the_lean_is_the_normals_angle_whichever_way_it_tilts() {
        for (roll, pitch) in (-12..=12).flat_map(|r| (-12..=12).map(move |p| (r, p))) {
            let (roll, pitch) = (2.0 * f64::from(roll), 2.0 * f64::from(pitch));
            let (said, is) = (lean_deg(roll, pitch), normal_off(roll, pitch));
            assert!((said - is).abs() < 1e-6, "{roll}, {pitch}: {said} of {is}");
        }
    }

    /// Past the cap the nearest pose of the cone is the one at the cap toward the same azimuth, and the distance told is no less than the ball metric's to it.
    #[test]
    fn a_tilt_past_the_cap_is_measured_with_the_way_it_moves_the_plate() {
        let region = TiltRegion::new(HOME, PIVOT, 21.2).unwrap();
        for toward in [0.0, 45.0, 90.0, 200.0] {
            let (s, c) = (toward * DEG).sin_cos();
            let at = |lean: f64| {
                let mut far = lean;
                for _ in 0..10 {
                    far *= lean / normal_off(far * c, far * s);
                }
                [HOME[0], HOME[1], HOME[2], far * c, far * s, 0.0]
            };
            for over in [0.1, 0.5, 1.0, 3.0] {
                let (past, cap) = (at(21.2 + over), at(21.2));
                let (said, is) = (
                    region.dist(&past),
                    ball_dist(&region.pose(&past), &region.pose(&cap)),
                );
                assert!(
                    said >= is - 1e-4,
                    "{over} deg past the cap toward {toward}: {is} mm away, said {said}"
                );
            }
        }
    }

    /// The REAL rig the streams of `rtcore/testdata/balance_stream.json` ran on, and the cone they were certified in.
    fn real() -> (CrankIK, TiltRegion) {
        let doc: serde_json::Value =
            serde_json::from_str(include_str!("../../../../../testdata/balance_stream.json"))
                .unwrap();
        let vec3 = |v: &serde_json::Value| std::array::from_fn(|i| v[i].as_f64().unwrap());
        let legs = std::array::from_fn(|i| {
            let g = &doc["legs"][i];
            LegGeom {
                upper: vec3(&g["upper"]),
                pivot: vec3(&g["pivot"]),
                e1: vec3(&g["e1"]),
                e2: vec3(&g["e2"]),
                w: vec3(&g["w"]),
                c: g["c"].as_f64().unwrap(),
                rod: g["rod"].as_f64().unwrap(),
            }
        });
        let cap = doc["cap_deg"].as_f64().unwrap();
        (
            CrankIK::new(vec3(&doc["center"]), legs),
            TiltRegion::new(vec3(&doc["home"]), vec3(&doc["pivot"]), cap).unwrap(),
        )
    }

    /// The gains hold over the whole cone, not only where they are read: at 3024 tilts no crank turns more per unit of any coordinate, either way, than
    /// half a percent over its gain (the budget is 14 % under the guard), and each gain is one some crank has.
    #[test]
    fn no_crank_turns_more_than_the_gains_anywhere_in_the_cone() {
        let (ik, region) = real();
        let gains = region.gains(&ik).unwrap();
        let map = InRegion {
            ik: &ik,
            region: &region,
            free: false,
        };
        let mut most = [0.0f64; AXES];
        for ring in 0..=20 {
            for turn in 0..144 {
                let lean = f64::from(ring) / 20.0 * region.cap_deg;
                let (s, c) = (f64::from(turn) * 2.5 * DEG).sin_cos();
                let x = [HOME[0], HOME[1], HOME[2], lean * c, lean * s, 0.0];
                for (axis, most) in most.iter_mut().enumerate() {
                    for by in [1e-4, -1e-4] {
                        let mut to = x;
                        to[axis] += by;
                        let (q, turned) = (map.cranks(&x).unwrap(), map.cranks(&to).unwrap());
                        let per_unit = q.iter().zip(&turned).map(|(a, b)| (b - a).abs());
                        *most = per_unit.fold(*most, |m, d| m.max(d / DEG / 1e-4));
                    }
                }
            }
        }
        for (axis, (gain, most)) in gains.iter().zip(&most).enumerate() {
            let of = most * CURVATURE / gain;
            assert!(
                (0.99..=1.005).contains(&of),
                "axis {axis}: {most} of {gain}"
            );
        }
    }

    /// A straight stop from the greatest speed the cranks may have (`V_G`, every axis in full), whichever way, asks no more than the budget of any crank at any
    /// instant, so the board reads no more at any spacing: in the cones the three balls are certified for, from as far past the cap as the filter may stand
    /// too, and in cones of pivots 40 mm apart, with caps from 8 to 24 deg.
    #[test]
    fn a_straight_stop_stays_within_the_budget_all_the_way() {
        const H: f64 = 1e-3; // s, small beside a stop (10 to 40 ms)
        let (ik, rig) = real();
        let mut most = 0.0f64;
        for (height, cap, past) in [
            (94.925, 21.2, AIM_MM), // tennis
            (72.87, 23.61, AIM_MM), // golf
            (76.07, 23.22, AIM_MM), // ping-pong
            (74.925, 21.2, 0.0),
            (114.925, 21.2, 0.0),
            (94.925, 12.0, 0.0),
            (94.925, 8.0, 0.0),
            (109.925, 24.0, 0.0),
        ] {
            let region = TiltRegion::new(rig.home, [0.0, 0.0, height], cap).unwrap();
            let map = InRegion {
                ik: &ik,
                region: &region,
                free: true,
            };
            let turned = |x: &Pose| map.cranks(x).unwrap().map(|q| q / DEG);
            let mut f = PoseFilter::new();
            f.follow_with(region.gains(&ik));
            for k in 0..10 * 24 * 24 {
                let (ring, turn, way) = (k / 576, k / 24 % 24, k % 24);
                let round = |k: u32, of: u32| {
                    (f64::from(k) / f64::from(of) * std::f64::consts::TAU).sin_cos()
                };
                let (lean, (s, c)) = (cap * f64::from(ring.min(8)) / 8.0, round(turn, 24));
                f.reset(region.nearest(&[0.0, 0.0, 0.0, lean * c, lean * s, 0.0]));
                if ring > 8 {
                    let by = 1.0 + past / region.rho() / DEG / cap;
                    (f.x[3], f.x[4]) = (f.x[3] * by, f.x[4] * by);
                }
                let (pitch, roll) = round(way, 24);
                let q = turned(&f.x);
                let mut full = [0.0; AXES];
                for (axis, by) in [(3, roll), (4, pitch)] {
                    let mut to = f.x;
                    to[axis] += 1e-3 * by;
                    let at = turned(&to);
                    for leg in 0..AXES {
                        full[leg] += (at[leg] - q[leg]).abs() / 1e-3;
                    }
                }
                let speed = V_G / full.iter().fold(0.0, |m: f64, v| m.max(*v));
                (f.v[3], f.v[4]) = (roll * speed, pitch * speed);
                let end = f.straight_stop();
                let lasts = 2.0 * (end[3] - f.x[3]).hypot(end[4] - f.x[4]) / speed;
                let at = |t: f64| {
                    let s = t - 0.5 * t * t / lasts;
                    let mut x = f.x;
                    (x[3], x[4]) = (x[3] + f.v[3] * s, x[4] + f.v[4] * s);
                    turned(&x)
                };
                for k in 0..=4 {
                    let t = lasts * f64::from(k) / 4.0;
                    let (a, b, c) = (at(t - H), at(t), at(t + H));
                    for leg in 0..AXES {
                        most = most.max((a[leg] - 2.0 * b[leg] + c[leg]).abs() / (H * H));
                    }
                }
            }
        }
        assert!((0.95 * A_G..=A_G).contains(&most), "{most} of {A_G}");
    }

    /// Cranks that a roll turns 3 deg per deg at level and hardly at all at the cap; no pose tilted past `reach` (deg) is reached.
    struct Fading {
        reach: f64,
    }

    impl CrankMap for Fading {
        fn cranks(&self, pose: &Pose) -> Option<Pose> {
            let lean2 = pose[3].powi(2) + pose[4].powi(2);
            let turned = 3.0 * pose[3] * (-lean2 / 50.0).exp();
            (lean2.sqrt() <= self.reach).then_some([turned * DEG; AXES])
        }
    }

    /// The gains are read at level too, by a step small beside any curve of the cranks; and there are none where the cranks do not reach all of the cone.
    #[test]
    fn the_gains_are_those_of_the_whole_cone_or_none() {
        let region = TiltRegion::new(HOME, PIVOT, 20.0).unwrap();
        let gains = region.gains(&Fading { reach: 21.0 }).unwrap();
        assert!((gains[3] - 3.0 * CURVATURE).abs() < 1e-5, "{gains:?}");
        assert!(region.gains(&Fading { reach: 19.0 }).is_none(), "the cap");
        // (the cap itself is reached, a step past it is not)
        let edge = region.gains(&Fading { reach: 20.0 + 1e-6 });
        assert!(edge.is_none(), "a step from the cap");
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
            free: false,
        };
        assert_eq!(map.cranks(&x), Some(region.pose(&x)));
        assert!(
            ball_dist(&x, &region.pose(&x)) > 1.0,
            "premise: the two differ"
        );
    }
}
