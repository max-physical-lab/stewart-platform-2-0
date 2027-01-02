//! The gimbal's rig: `{"kind": "axes"}`, nothing more. The angle is the axis' own, so there is no geometry, and both axes turn without limit;
//! gear ratios are the firmware's (`machine.h`) and directions the config's `sign`.

use serde::Deserialize;
use sp2_core::AXES;
use sp2_core::machine::{Kinematics, Lash};

use crate::serial_port::PortFd;

pub fn check_lash(set: bool) -> Result<(), String> {
    if set {
        return Err("config lash_deg: the gimbal has no backlash model".to_string());
    }
    Ok(())
}

pub fn build_lash(_deg: Option<[f64; AXES]>, _ik: &Kinematics) -> Option<Lash> {
    None
}

/// Nothing is kept on over AUX.
#[derive(Debug, Default)]
pub struct ImuRange;

impl ImuRange {
    pub fn new() -> Self {
        Self
    }

    pub fn heard(&mut self, _text: &str, _now: f64) {}

    pub fn due(&mut self, _now: f64) -> bool {
        false
    }
}

pub fn write_ask(_port: &PortFd, _seq: &mut u16) -> Result<(), String> {
    Ok(())
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct RigFile {
    #[serde(rename = "kind")]
    _kind: String,
}

pub fn parse_rig(kind: Option<&str>, text: &str) -> Result<Kinematics, String> {
    if kind != Some("axes") {
        return Err(
            "this daemon is built for the gimbal: rig.json must be of kind \"axes\" (a rig of crank legs is the Stewart's)"
                .to_string(),
        );
    }
    serde_json::from_str::<RigFile>(text).map_err(|e| format!("parse rig.json: {e}"))?;
    Ok(Kinematics)
}

#[cfg(test)]
#[allow(clippy::unwrap_used, clippy::expect_used)]
mod tests {
    use crate::rig::{DaemonConfigFile, parse_rig_json};

    #[test]
    fn a_rig_of_axes_opens_and_any_other_is_refused_by_name() {
        parse_rig_json(r#"{"kind":"axes"}"#).unwrap();
        for other in [r#"{"legs":[]}"#, r#"{"kind":"crank"}"#] {
            let why = parse_rig_json(other).unwrap_err();
            assert!(why.contains("built for the gimbal"), "{why}");
        }
        let travel = r#"{"kind":"axes","axes":[{"min_deg":-170,"max_deg":170}]}"#;
        assert!(parse_rig_json(travel).is_err(), "the gimbal has no travel");
        let config: DaemonConfigFile = serde_json::from_str(
            r#"{"addr":[1,2],"sign":[1,1],"turns":[0,0],"current":[800,800],"lash_deg":[0,0]}"#,
        )
        .unwrap();
        assert!(config.validate().unwrap_err().contains("no backlash model"));
    }
}
