//! The daemon's Stewart: six crank legs read into `CrankIK`, their backlash model and the plate IMU's stream (`imu_range`).

mod imu_range;

pub use imu_range::{ImuRange, write_ask};

use serde::Deserialize;
use sp2_core::AXES;
use sp2_core::machine::stewart::kin::{CrankIK, LashIK, LegGeom};

pub fn check_lash(_set: bool) -> Result<(), String> {
    Ok(())
}

pub fn build_lash(deg: Option<[f64; AXES]>, ik: &CrankIK) -> Option<LashIK> {
    deg.map(|deg| {
        let rad = core::array::from_fn(|i| deg[i].to_radians());
        LashIK::new(*ik, rad)
    })
}

#[derive(Deserialize)]
struct RigFile {
    platform: PlatformSpec,
    legs: Vec<LegSpec>,
}

#[derive(Deserialize)]
struct PlatformSpec {
    center: [f64; 3],
}

#[derive(Deserialize)]
struct LegSpec {
    joints: Vec<JointSpec>,
    lower: [f64; 3],
    upper: [f64; 3],
    mount: MountSpec,
}

#[derive(Deserialize)]
struct JointSpec {
    point: [f64; 3],
    dir: [f64; 3],
}

#[derive(Deserialize)]
struct MountSpec {
    #[serde(rename = "R")]
    r: [[f64; 3]; 3],
    t: [f64; 3],
}

pub fn parse_rig(kind: Option<&str>, text: &str) -> Result<CrankIK, String> {
    if let Some(kind) = kind {
        return Err(format!(
            "this daemon is built for the Stewart: rig.json must be the crank legs, not of kind \"{kind}\""
        ));
    }
    let rig: RigFile = serde_json::from_str(text).map_err(|e| format!("parse rig.json: {e}"))?;
    if rig.legs.len() != AXES {
        return Err(format!(
            "rig.json has {} legs, expected {AXES}",
            rig.legs.len()
        ));
    }
    let mut legs = [LegGeom {
        upper: [0.0; 3],
        pivot: [0.0; 3],
        e1: [1.0, 0.0, 0.0],
        e2: [0.0, 0.0, 1.0],
        w: [0.0, 1.0, 0.0],
        c: 1.0,
        rod: 1.0,
    }; AXES];
    for (i, lg) in rig.legs.iter().enumerate() {
        let j0 = lg
            .joints
            .first()
            .ok_or_else(|| format!("leg {i} has no joints"))?;
        let mr = [
            lg.mount.r[0][0],
            lg.mount.r[0][1],
            lg.mount.r[0][2],
            lg.mount.r[1][0],
            lg.mount.r[1][1],
            lg.mount.r[1][2],
            lg.mount.r[2][0],
            lg.mount.r[2][1],
            lg.mount.r[2][2],
        ];
        legs[i] = LegGeom::from_rig_points(j0.point, j0.dir, lg.lower, lg.upper, mr, lg.mount.t)
            .map_err(|e| format!("leg {i}: {e}"))?;
    }
    Ok(CrankIK::new(rig.platform.center, legs))
}

#[cfg(all(test, machine = "stewart"))]
/// The symmetric six-leg rig of `tests/host_stall_reseat.rs` (test-only).
pub(crate) fn symmetric_ik() -> CrankIK {
    let center = [0.0, 0.0, 180.0];
    let (r_base, r_plate, crank) = (135.0, 110.0, 80.0);
    let mut legs = [LegGeom {
        upper: [0.0; 3],
        pivot: [0.0; 3],
        e1: [1.0, 0.0, 0.0],
        e2: [0.0, 0.0, 1.0],
        w: [0.0, 1.0, 0.0],
        c: crank,
        rod: 180.0,
    }; AXES];
    for (i, slot) in legs.iter_mut().enumerate() {
        let pair = (i / 2) as f64;
        let sign = if i % 2 == 0 { 1.0 } else { -1.0 };
        let base_ang = pair * (std::f64::consts::TAU / 3.0) + sign * 0.25;
        let plate_ang = pair * (std::f64::consts::TAU / 3.0) + sign * 0.18;
        let pivot = [r_base * base_ang.cos(), r_base * base_ang.sin(), 0.0];
        let upper = [r_plate * plate_ang.cos(), r_plate * plate_ang.sin(), 180.0];
        let tang = [-base_ang.sin() * sign, base_ang.cos() * sign, 0.0];
        let lower = [
            pivot[0] + crank * tang[0],
            pivot[1] + crank * tang[1],
            pivot[2],
        ];
        let rod = ((upper[0] - lower[0]).powi(2)
            + (upper[1] - lower[1]).powi(2)
            + (upper[2] - lower[2]).powi(2))
        .sqrt();
        *slot = LegGeom {
            upper,
            pivot,
            e1: tang,
            e2: [0.0, 0.0, 1.0],
            w: [base_ang.cos(), base_ang.sin(), 0.0],
            c: crank,
            rod,
        };
    }
    CrankIK::new(center, legs)
}

#[cfg(test)]
#[allow(clippy::expect_used)]
mod tests {
    #[test]
    fn a_rig_of_axes_is_refused_by_name() {
        let why = crate::rig::parse_rig_json(r#"{"kind":"axes","axes":[]}"#)
            .expect_err("a gimbal rig opened on the Stewart");
        assert!(why.contains("built for the Stewart"), "{why}");
    }
}
