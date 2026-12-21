//! The moving-gyro alarm's numbers are the measurement's (#1617): `design/imu/2026-12-21-gyro-residual/result.json` is their one source, and the
//! constants in `engine/gyro.rs` are held to it.
#![allow(clippy::unwrap_used, clippy::expect_used)]

use std::path::PathBuf;

use serde_json::Value;
use sp2_core::engine::gyro::{
    BIAS_RAD_S, FREEZE_SAMPLES, MAX_GAP_S, MOUNT, THRESHOLD_DEG, WINDOW_S,
};
use sp2_core::kin::DEG;

fn result() -> Value {
    let path = PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .join("../../../design/imu/2026-12-21-gyro-residual/result.json");
    serde_json::from_str(&std::fs::read_to_string(path).unwrap()).unwrap()
}

#[test]
fn the_rule_is_the_one_the_measurement_recommended() {
    let doc = result();
    let rec = &doc["recommendation"];
    assert_eq!(rec["angle_thr_deg"].as_f64().unwrap(), THRESHOLD_DEG);
    assert_eq!(rec["angle_window_s"].as_f64().unwrap(), WINDOW_S);
    assert_eq!(
        doc["telemetry"]["freeze_guard_samples"].as_u64().unwrap() as usize,
        FREEZE_SAMPLES
    );
    assert!(
        doc["telemetry"]["guard"]
            .as_str()
            .unwrap()
            .contains(&format!("exceeds {} ms", (MAX_GAP_S * 1e3).round()))
    );
}

#[test]
fn the_bias_and_the_gains_are_the_fit() {
    let doc = result();
    let fit = &doc["fit"];
    for (i, b) in fit["bias_dps"].as_array().unwrap().iter().enumerate() {
        assert_eq!(BIAS_RAD_S[i], b.as_f64().unwrap() * DEG, "bias axis {i}");
    }
    let k: Vec<f64> = fit["k"]
        .as_array()
        .unwrap()
        .iter()
        .map(|v| v.as_f64().unwrap())
        .collect();
    let a0 = [
        [0.0, -0.5, 3f64.sqrt() / 2.0],
        [0.0, -(3f64.sqrt() / 2.0), -0.5],
        [1.0, 0.0, 0.0],
    ];
    for i in 0..3 {
        for j in 0..3 {
            assert!(
                (MOUNT[i][j] * k[j] - a0[i][j]).abs() < 1e-12,
                "mount [{i}][{j}]"
            );
        }
    }
}
