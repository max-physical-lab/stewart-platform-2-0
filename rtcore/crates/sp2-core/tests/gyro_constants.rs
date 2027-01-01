//! The moving-gyro alarm's numbers are the measurement's (#1617): `design/imu/2026-12-21-gyro-residual/result.json` is their one source, and the
//! constants in `engine/gyro.rs` are held to it.
#![cfg(machine = "stewart")]
#![allow(clippy::unwrap_used, clippy::expect_used)]

use std::path::PathBuf;

use serde_json::Value;
use sp2_core::imu::RANGE_COMMAND;
use sp2_core::machine::stewart::gyro::{
    BIAS_RAD_S, FREEZE_SAMPLES, GYRO_FULL_SCALE_DPS, MAX_GAP_S, MOUNT, THRESHOLD_DEG, WINDOW_S,
};
use sp2_core::machine::stewart::kin::DEG;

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

/// The line the daemon sends is the ranges every host tool reads the sensor at (`host/sense/imumount.py` `RANGE`), and its gyro full scale is the
/// one the alarm scales the counts by.
#[test]
fn the_range_line_the_daemon_sends_is_the_hosts_range() {
    let path = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../../host/sense/imumount.py");
    let src = std::fs::read_to_string(path).unwrap();
    let args: Vec<u32> = src
        .lines()
        .find_map(|l| l.strip_prefix("RANGE = Range(")?.strip_suffix(')'))
        .expect("host/sense/imumount.py has no `RANGE = Range(a, g, d)` line")
        .split(',')
        .map(|v| v.trim().parse().unwrap())
        .collect();
    assert_eq!(
        RANGE_COMMAND,
        format!("imu cfg {} {} {}", args[0], args[1], args[2])
    );
    assert_eq!(250 << args[1], GYRO_FULL_SCALE_DPS);
}
