//! The gimbal's rig: how far each axis may travel. The angle is the axis' own, so there is no geometry; gear ratios are the firmware's
//! (`machine.h`) and directions the config's `sign`.
//!
//! `{"kind": "axes", "axes": [{"min_deg": -170, "max_deg": 170}, {"min_deg": -30, "max_deg": 60}]}` (pan, tilt; zero inside each).

use serde::Deserialize;
use sp2_core::AXES;
use sp2_core::machine::Kinematics;

#[derive(Deserialize)]
struct RigFile {
    axes: [Axis; AXES],
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Axis {
    min_deg: f64,
    max_deg: f64,
}

pub fn parse_rig(kind: Option<&str>, text: &str) -> Result<Kinematics, String> {
    if kind != Some("axes") {
        return Err(
            "this daemon is built for the gimbal: rig.json must be of kind \"axes\" (a rig of crank legs is the Stewart's)"
                .to_string(),
        );
    }
    let rig: RigFile = serde_json::from_str(text).map_err(|e| format!("parse rig.json: {e}"))?;
    Kinematics::new(
        rig.axes.each_ref().map(|a| a.min_deg),
        rig.axes.each_ref().map(|a| a.max_deg),
    )
}

#[cfg(test)]
#[allow(clippy::unwrap_used, clippy::expect_used)]
mod tests {
    use crate::rig::{DaemonConfigFile, parse_rig_json};

    const GOOD: &str =
        r#"{"kind":"axes","axes":[{"min_deg":-170,"max_deg":170},{"min_deg":-30,"max_deg":60}]}"#;

    #[test]
    fn a_rig_of_axes_opens_and_any_other_is_refused_by_name() {
        let ik = parse_rig_json(GOOD).unwrap();
        assert!(ik.reachable(&[170.0, 60.0]) && !ik.reachable(&[0.0, 61.0]));
        for other in [r#"{"legs":[]}"#, r#"{"kind":"crank"}"#] {
            let why = parse_rig_json(other).unwrap_err();
            assert!(why.contains("built for the gimbal"), "{why}");
        }
        let short = r#"{"kind":"axes","axes":[{"min_deg":-170,"max_deg":170}]}"#;
        assert!(parse_rig_json(short).is_err());
        let config: DaemonConfigFile = serde_json::from_str(
            r#"{"addr":[1,2],"sign":[1,1],"turns":[0,0],"current":[800,800],"lash_deg":[0,0]}"#,
        )
        .unwrap();
        assert!(config.validate().unwrap_err().contains("no backlash model"));
    }
}
