//! The two files the daemon opens with: the rig (`--rig`, the machine's geometry) and the config (`--config`, its wiring).

use std::fs;
use std::path::Path;

use serde::Deserialize;
use sp2_core::AXES;
use sp2_core::machine::Kinematics;
#[cfg(machine = "stewart")]
use sp2_core::machine::stewart::kin::{CrankIK, LashIK};

use crate::machine;

use crate::serial_io::SerialConfig;

/// Optional JSON config file (`--config`) passed by the Python hub so calibration,
/// wiring and backlash come from one source of truth. The wiring
/// (`addr`/`sign`/`turns`/`current`) is required in it (#1677): absent or null is a
/// parse error, never identity wiring.
#[derive(Debug, Deserialize)]
pub struct DaemonConfigFile {
    pub expected_fw: Option<u32>,
    pub addr: [u8; AXES],
    pub sign: [i8; AXES],
    pub turns: [i16; AXES],
    pub current: [u16; AXES],
    pub q_ref: Option<[Option<f32>; AXES]>,
    #[serde(default)]
    pub adoptable: Vec<u32>,
    pub link_timeout_s: Option<f64>,
    pub lash_deg: Option<[f64; AXES]>,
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
        if cfg!(machine = "gimbal") && self.lash_deg.is_some() {
            return Err("config lash_deg: the gimbal has no backlash model".to_string());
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

    #[cfg(machine = "stewart")]
    pub fn build_lash(&self, ik: &CrankIK) -> Option<LashIK> {
        self.lash_deg.map(|deg| {
            let rad = core::array::from_fn(|i| deg[i].to_radians());
            LashIK::new(*ik, rad)
        })
    }
}

/// The rig file's `kind`: none on crank legs (the Stewart's `rig.json`), `"axes"` on axes that are turned directly.
fn rig_kind(text: &str) -> Result<Option<String>, String> {
    #[derive(Deserialize)]
    struct Kind {
        kind: Option<String>,
    }
    serde_json::from_str::<Kind>(text)
        .map(|k| k.kind)
        .map_err(|e| format!("parse rig.json: {e}"))
}

/// The kinematics of `rig.json`, which must be of this build's machine: the other machine's file is refused by name.
pub fn parse_rig_json(text: &str) -> Result<Kinematics, String> {
    machine::parse_rig(rig_kind(text)?.as_deref(), text)
}

pub fn load_rig(path: &Path) -> Result<Kinematics, String> {
    let text = fs::read_to_string(path).map_err(|e| format!("read {}: {e}", path.display()))?;
    parse_rig_json(&text)
}

#[cfg(test)]
#[allow(clippy::unwrap_used)]
mod tests {
    use super::*;

    #[cfg(machine = "stewart")]
    const HUB_CONFIG: &str = r#"{"addr": [1, 2, 3, 4, 5, 6], "sign": [1, 1, 1, 1, 1, 1], "turns": [-3, 2, -1, 3, -1, 2], "current": [3000, 3000, 3000, 3000, 3000, 3000], "q_ref": null, "expected_fw": 2765372184, "link_timeout_s": 0.3}"#;
    #[cfg(machine = "gimbal")]
    const HUB_CONFIG: &str = r#"{"addr": [1, 2], "sign": [1, 1], "turns": [-3, 2], "current": [1600, 1600], "q_ref": null, "expected_fw": 2765372184, "link_timeout_s": 0.3}"#;

    /// #1565: the config the hub writes (`host/rtclient/machine.py` `_calib_to_daemon_config`, rev 2063 of the REAL calibration) parses to the
    /// expected firmware. A null or missing expected fw would skip the handshake's check, so this is pinned on the exact JSON.
    #[test]
    fn the_hub_config_keeps_the_expected_firmware() {
        let cfg: DaemonConfigFile = serde_json::from_str(HUB_CONFIG).unwrap();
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
        let addr: [u8; AXES] = core::array::from_fn(|i| [9, 8, 7, 6, 5, 4][i]);
        let sign: [i8; AXES] = core::array::from_fn(|i| [-1, -1, 1, 1, -1, 1][i]);
        let turns: [i16; AXES] = core::array::from_fn(|i| [3, 2, 1, -1, -2, -3][i]);
        let current: [u16; AXES] =
            core::array::from_fn(|i| [1000, 1100, 1200, 1300, 1400, 1500][i]);
        let full = [
            ("addr", format!("{addr:?}")),
            ("sign", format!("{sign:?}")),
            ("turns", format!("{turns:?}")),
            ("current", format!("{current:?}")),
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
        for (field, _) in &full {
            let field = *field;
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
        let cfg: DaemonConfigFile = serde_json::from_str(&text(None, None)).unwrap();
        let serial = cfg.into_serial("dev".to_string(), 1.0);
        assert_eq!(serial.addr, addr);
        assert_eq!(serial.sign, sign);
        assert_eq!(serial.turns, turns);
        assert_eq!(serial.current, current);
    }
}
