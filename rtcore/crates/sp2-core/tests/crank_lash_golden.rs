//! `CrankIK`/`LashIK` against the shared golden `tests/fixtures/crank_lash_golden.json`, which
//! `tests/test_crank_lash_golden.py` drives through the Python `kin/crank.py`/`kin/lash.py`: one
//! fixture, both implementations, the tolerances stated in the fixture itself.
#![cfg(machine = "stewart")]
#![allow(clippy::unwrap_used, clippy::expect_used)]

use std::fs;
use std::path::PathBuf;

use serde_json::Value;
use sp2_core::AXES;
use sp2_core::machine::stewart::kin::crank::{CrankIK, DEFAULT_FK_ITERS, DEFAULT_FK_TOL, LegGeom};
use sp2_core::machine::stewart::kin::lash::{BAND, FK_PASSES, FK_TOL, LashIK, static_load};

fn load_fixture() -> Value {
    let path = PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .join("../../../tests/fixtures/crank_lash_golden.json");
    let text = fs::read_to_string(&path).expect("read crank_lash_golden.json");
    serde_json::from_str(&text).expect("parse crank_lash_golden.json")
}

fn arr3(v: &Value) -> [f64; 3] {
    core::array::from_fn(|i| v[i].as_f64().unwrap())
}

fn arr6(v: &Value) -> [f64; AXES] {
    core::array::from_fn(|i| v[i].as_f64().unwrap())
}

fn check(name: &str, what: &str, got: f64, want: &Value, tol: f64) {
    let want = want.as_f64().unwrap();
    assert!(
        (got - want).abs() <= tol,
        "{name}: {what} {got} != {want} (tol {tol})"
    );
}

#[test]
fn crank_lash_match_the_shared_golden() {
    let fixture = load_fixture();
    let tol = &fixture["tolerances"];
    let (tol_q, tol_pose, tol_load, tol_jac) = (
        tol["q_rad"].as_f64().unwrap(),
        tol["pose"].as_f64().unwrap(),
        tol["load"].as_f64().unwrap(),
        tol["jacobian"].as_f64().unwrap(),
    );
    let c = &fixture["constants"];
    assert_eq!(BAND, c["BAND"].as_f64().unwrap(), "BAND");
    assert_eq!(
        FK_PASSES,
        c["FK_PASSES"].as_u64().unwrap() as usize,
        "FK_PASSES"
    );
    assert_eq!(FK_TOL, c["FK_TOL"].as_f64().unwrap(), "FK_TOL");

    let legs: [LegGeom; AXES] = core::array::from_fn(|i| {
        let leg = &fixture["legs"][i];
        LegGeom {
            upper: arr3(&leg["upper"]),
            pivot: arr3(&leg["pivot"]),
            e1: arr3(&leg["e1"]),
            e2: arr3(&leg["e2"]),
            w: arr3(&leg["w"]),
            c: leg["c"].as_f64().unwrap(),
            rod: leg["rod"].as_f64().unwrap(),
        }
    });
    let ik = CrankIK::new(arr3(&fixture["center"]), legs);
    let branch: Vec<u64> = fixture["branch"]
        .as_array()
        .unwrap()
        .iter()
        .map(|b| b.as_u64().unwrap())
        .collect();
    assert_eq!(
        ik.branch.iter().map(|b| u64::from(*b)).collect::<Vec<_>>(),
        branch,
        "branch"
    );
    let lik = LashIK::new(ik, arr6(&fixture["beta_rad"]));

    let cases = fixture["cases"].as_array().unwrap();
    assert!(!cases.is_empty());
    for case in cases {
        let name = case["name"].as_str().unwrap();
        let pose = arr6(&case["pose"]);
        let (q, ok) = ik.reach(&pose, None, None);
        let want_ok = &case["ok"];
        for i in 0..AXES {
            assert_eq!(ok[i], want_ok[i].as_bool().unwrap(), "{name}: ok leg {i}");
            if !case["q"][i].is_null() {
                let want = case["q"][i].as_f64().unwrap();
                assert!(
                    (q[i] - want).abs() <= tol_q,
                    "{name}: q leg {i} {} != {want}",
                    q[i]
                );
            }
        }
        if case["jacobian"].is_null() {
            continue;
        }
        let jac = ik
            .jacobian(&pose, None)
            .expect("jacobian at a reachable pose");
        for i in 0..AXES {
            for j in 0..AXES {
                check(
                    name,
                    "jacobian",
                    jac[i][j],
                    &case["jacobian"][i][j],
                    tol_jac,
                );
            }
        }
        let load = static_load(&ik, &pose, None).expect("static load at a reachable pose");
        for i in 0..AXES {
            check(name, "load", load[i], &case["load"][i], tol_load);
        }
        let offset = lik.offset(&pose, None).expect("lash offset");
        for i in 0..AXES {
            check(
                name,
                "lash_offset",
                offset[i],
                &case["lash_offset"][i],
                tol_q,
            );
        }
        let (enc, enc_ok) = lik.reach(&pose, None, None);
        assert!(enc_ok.iter().all(|b| *b), "{name}: encoder reach ok");
        for i in 0..AXES {
            check(name, "encoder", enc[i], &case["encoder"][i], tol_q);
        }
        let guess = arr6(&case["guess"]);
        let q_want = arr6(&case["q"]);
        let fwd = ik
            .forward(&q_want, &guess, DEFAULT_FK_TOL, DEFAULT_FK_ITERS)
            .expect("crank FK");
        for i in 0..AXES {
            check(name, "forward", fwd[i], &case["forward"][i], tol_pose);
        }
        let enc_want = arr6(&case["encoder"]);
        let lfwd = lik.forward(&enc_want, &guess).expect("lash FK");
        for i in 0..AXES {
            check(
                name,
                "lash_forward",
                lfwd[i],
                &case["lash_forward"][i],
                tol_pose,
            );
        }
    }
}
