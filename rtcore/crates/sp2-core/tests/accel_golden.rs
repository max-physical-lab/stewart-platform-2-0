//! Byte-for-byte agreement of `sp2_core::safety::accel::AccelGuard` with the host's reading of a path
//! (`host/safety/accel.py` `guard_readings`) on `tests/fixtures/accel_guard_vectors.json`, the vectors
//! `tests/test_accel_guard_golden.py` reads through it.
#![cfg(machine = "stewart")]
#![allow(clippy::unwrap_used, clippy::expect_used)]

use std::fs;
use std::path::PathBuf;

use serde_json::Value;
use sp2_core::AXES;
use sp2_core::safety::accel::{AccelGuard, GuardTrip};

fn load_fixture() -> Value {
    let path = PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .join("../../../tests/fixtures/accel_guard_vectors.json");
    let text = fs::read_to_string(&path).expect("read accel_guard_vectors.json");
    serde_json::from_str(&text).expect("parse accel_guard_vectors.json")
}

#[test]
fn accel_guard_matches_the_shared_vectors() {
    let fixture = load_fixture();
    let cases = fixture["cases"].as_array().unwrap();
    assert!(!cases.is_empty());
    for case in cases {
        let name = case["name"].as_str().unwrap();
        let pushes = case["pushes"].as_array().unwrap();
        let expect = case["expect"].as_array().unwrap();
        assert_eq!(pushes.len(), expect.len(), "{name}: pushes/expect length");
        let mut guard = AccelGuard::new();
        for (push, want) in pushes.iter().zip(expect) {
            let t = push[0].as_f64().unwrap();
            let qdeg = push[1].as_array().unwrap();
            let q_rad: [f64; AXES] =
                core::array::from_fn(|i| qdeg[i].as_f64().unwrap().to_radians());
            if want == "ok" {
                assert!(
                    guard.push(t, &q_rad).is_ok(),
                    "{name}: expected ok at t={t}"
                );
            } else {
                let trip = &want["trip"];
                match guard.push(t, &q_rad) {
                    Err(GuardTrip::Accel {
                        leg,
                        accel_deg_s2,
                        t: trip_t,
                    }) => {
                        assert_eq!(
                            leg,
                            trip["leg"].as_u64().unwrap() as usize,
                            "{name}: trip leg"
                        );
                        let want_a = trip["accel_deg_s2"].as_f64().unwrap();
                        assert!(
                            (accel_deg_s2 - want_a).abs() <= 1e-6 * want_a.abs().max(1.0),
                            "{name}: accel {accel_deg_s2} != {want_a}"
                        );
                        assert!((trip_t - t).abs() < 1e-12, "{name}: trip t");
                    }
                    other => unreachable!("{name}: expected an Accel trip at t={t}, got {other:?}"),
                }
            }
        }
    }
}
