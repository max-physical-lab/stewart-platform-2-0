//! Load `rig.json` into `sp2_core::kin::CrankIK`.

use std::fs;
use std::path::Path;

use serde::Deserialize;
use sp2_core::LEGS;
use sp2_core::kin::{CrankIK, LashIK, LegGeom};

use crate::serial_io::SerialConfig;

/// Optional JSON config file (`--config`) passed by the Python hub so calibration,
/// wiring, backlash, and clock parameters come from one source of truth. The wiring
/// (`addr`/`sign`/`turns`/`current`) is required in it (#1677): absent or null is a
/// parse error, never identity wiring.
#[derive(Debug, Deserialize)]
pub struct DaemonConfigFile {
    pub expected_fw: Option<u32>,
    pub addr: [u8; LEGS],
    pub sign: [i8; LEGS],
    pub turns: [i16; LEGS],
    pub current: [u16; LEGS],
    pub q_ref: Option<[Option<f32>; LEGS]>,
    #[serde(default)]
    pub adoptable: Vec<u32>,
    pub link_timeout_s: Option<f64>,
    pub rise: Option<f64>,
    pub rebase: Option<f64>,
    pub lash_deg: Option<[f64; LEGS]>,
}

impl DaemonConfigFile {
    pub fn load(path: &Path) -> Result<Self, String> {
        let text = fs::read_to_string(path).map_err(|e| format!("read {}: {e}", path.display()))?;
        let cfg: Self =
            serde_json::from_str(&text).map_err(|e| format!("parse {}: {e}", path.display()))?;
        cfg.validate()?;
        Ok(cfg)
    }

    pub fn validate(&self) -> Result<(), String> {
        if let Some(t) = self.link_timeout_s
            && (!t.is_finite() || t <= 0.0)
        {
            return Err(format!("config link_timeout_s must be finite > 0, got {t}"));
        }
        if let Some(r) = self.rise
            && (!r.is_finite() || r <= 0.0)
        {
            return Err(format!("config rise must be finite > 0, got {r}"));
        }
        if let Some(r) = self.rebase
            && (!r.is_finite() || r <= 0.0)
        {
            return Err(format!("config rebase must be finite > 0, got {r}"));
        }
        if let Some(deg) = self.lash_deg
            && !deg.iter().all(|v| v.is_finite())
        {
            return Err("config lash_deg contains non-finite value".to_string());
        }
        Ok(())
    }

    pub fn into_serial(&self, device: String, default_timeout_s: f64) -> SerialConfig {
        SerialConfig {
            device,
            expected_fw: self.expected_fw,
            addr: self.addr,
            sign: self.sign,
            turns: self.turns,
            current: self.current,
            q_ref: self.q_ref,
            adoptable: self.adoptable.clone(),
            link_timeout_s: self.link_timeout_s.unwrap_or(default_timeout_s),
        }
    }

    pub fn build_lash(&self, ik: &CrankIK) -> Option<LashIK> {
        self.lash_deg.map(|deg| {
            let rad = core::array::from_fn(|i| deg[i].to_radians());
            LashIK::new(*ik, rad)
        })
    }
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

pub fn load_rig(path: &Path) -> Result<CrankIK, String> {
    let text = fs::read_to_string(path).map_err(|e| format!("read {}: {e}", path.display()))?;
    parse_rig_json(&text)
}

pub fn parse_rig_json(text: &str) -> Result<CrankIK, String> {
    let rig: RigFile = serde_json::from_str(text).map_err(|e| format!("parse rig.json: {e}"))?;
    if rig.legs.len() != LEGS {
        return Err(format!(
            "rig.json has {} legs, expected {LEGS}",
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
    }; LEGS];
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

#[cfg(test)]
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
    }; LEGS];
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
#[allow(clippy::unwrap_used)]
mod tests {
    use super::*;

    /// #1565: the config the hub writes (`host/rtclient/machine.py` `_calib_to_daemon_config`, rev 2063 of the REAL calibration) parses to the
    /// expected firmware. A null or missing expected fw would skip the handshake's check, so this is pinned on the exact JSON.
    #[test]
    fn the_hub_config_keeps_the_expected_firmware() {
        let json = r#"{"addr": [1, 2, 3, 4, 5, 6], "sign": [1, 1, 1, 1, 1, 1], "turns": [-3, 2, -1, 3, -1, 2], "current": [3000, 3000, 3000, 3000, 3000, 3000], "q_ref": null, "expected_fw": 2765372184, "link_timeout_s": 0.3}"#;
        let cfg: DaemonConfigFile = serde_json::from_str(json).unwrap();
        assert_eq!(cfg.expected_fw, Some(0xA4D4_3B18));
        assert_eq!(
            cfg.into_serial("dev".to_string(), 1.0).expected_fw,
            Some(0xA4D4_3B18)
        );
    }

    /// #1677: a config file that omits (or nulls) the wiring must be refused, not read as identity wiring
    /// ([1..6] / sign +1 / turns 0 / default current): the hub always writes all four, so a file without them
    /// is not a wiring anyone chose.
    #[test]
    fn a_config_file_without_the_wiring_is_refused() {
        let full = [
            ("addr", "[9, 8, 7, 6, 5, 4]"),
            ("sign", "[-1, -1, 1, 1, -1, 1]"),
            ("turns", "[3, 2, 1, -1, -2, -3]"),
            ("current", "[1000, 1100, 1200, 1300, 1400, 1500]"),
        ];
        let text = |omit: Option<&str>, null: Option<&str>| {
            let fields: Vec<String> = full
                .iter()
                .filter(|(k, _)| Some(*k) != omit)
                .map(|(k, v)| {
                    if Some(*k) == null {
                        format!("\"{k}\": null")
                    } else {
                        format!("\"{k}\": {v}")
                    }
                })
                .collect();
            format!("{{{}}}", fields.join(", "))
        };
        for (field, _) in full {
            let missing = text(Some(field), None);
            assert!(
                serde_json::from_str::<DaemonConfigFile>(&missing).is_err(),
                "config without {field} must be refused: {missing}"
            );
            let nulled = text(None, Some(field));
            assert!(
                serde_json::from_str::<DaemonConfigFile>(&nulled).is_err(),
                "config with null {field} must be refused: {nulled}"
            );
        }
        let cfg: DaemonConfigFile =
            serde_json::from_str(&text(None, None)).unwrap(); // (the hub's full wiring parses)
        let serial = cfg.into_serial("dev".to_string(), 1.0);
        assert_eq!(serial.addr, [9, 8, 7, 6, 5, 4]);
        assert_eq!(serial.sign, [-1, -1, 1, 1, -1, 1]);
        assert_eq!(serial.turns, [3, 2, 1, -1, -2, -3]);
        assert_eq!(serial.current, [1000, 1100, 1200, 1300, 1400, 1500]);
    }
}
