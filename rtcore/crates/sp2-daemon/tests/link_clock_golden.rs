//! The daemon's reader of the host's link clock file agrees with `host/base/clock.py` `Clock.now` on every golden case
//! (`rtcore/testdata/link_clock_golden.json`). `tests/test_link_clock_golden.py` checks the Python side against the same file.

#![cfg(machine = "stewart")]
use std::error::Error;
use std::path::PathBuf;

use sp2_daemon::link_clock::LinkClock;

type TestResult = Result<(), Box<dyn Error>>;

#[test]
fn the_reader_reproduces_every_golden_value() -> TestResult {
    let golden =
        PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../testdata/link_clock_golden.json");
    let doc: serde_json::Value = serde_json::from_str(&std::fs::read_to_string(golden)?)?;
    let cases = doc["cases"]
        .as_array()
        .ok_or("golden: cases is not an array")?;
    assert!(!cases.is_empty(), "golden: no cases");
    for case in cases {
        let name = case["name"]
            .as_str()
            .ok_or("golden: a case without a name")?;
        let mut bytes = Vec::new();
        for f in case["floats"].as_array().ok_or("golden: floats")? {
            bytes.extend_from_slice(&f.as_f64().ok_or("golden: a float")?.to_ne_bytes());
        }
        let path = std::env::temp_dir().join(format!("sp2-golden-{}-{name}", std::process::id()));
        std::fs::write(&path, &bytes)?;
        let mut clock = LinkClock::open(&path)?;
        for step in case["steps"].as_array().ok_or("golden: steps")? {
            let m = step["m"].as_f64().ok_or("golden: m")?;
            let want = step["now"].as_f64().ok_or("golden: now")?;
            let got = clock.now_at(m)?;
            assert!(
                (got - want).abs() < 1e-12,
                "{name}: now_at({m}) = {got}, the host's Clock.now gives {want}"
            );
        }
        std::fs::remove_file(&path)?;
    }
    Ok(())
}
