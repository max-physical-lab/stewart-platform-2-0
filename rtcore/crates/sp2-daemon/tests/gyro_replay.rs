//! The moving-gyro alarm on a stretch of a REAL tape (#1617): `rtcore/testdata/gyro_replay.json` holds the ESP's raw lines and each leg's reads as
//! the engine saw them arrive (made by `host/analysis/gyroreplay.py`). The clean stretch must not alarm; a crank slip of 13.5 deg (three stage-2 teeth) on one leg, or of
//! 13.5 deg on three legs the same way, added to the gyro's stream must alarm within 100 ms of its start for slips lasting 10 to 100 ms; a
//! stretch of the gyro's stream cut out must leave the alarm blind, not alarming.
//!
//! Out of scope by requirement (#1692): a slip turning the plate under the 5 deg threshold; the camera catches those.
#![cfg(machine = "stewart")]
#![allow(clippy::unwrap_used, clippy::expect_used, clippy::panic)]

use std::path::PathBuf;

use serde_json::Value;
use sp2_core::AXES;
use sp2_core::clock::ClockModel;
use sp2_core::engine::{Blind, GyroState};
use sp2_core::fw_cfg::{PLAY_REBASE, RISE};
use sp2_core::imu::{ImuLine, parse};
use sp2_core::machine::stewart::gyro::{GYRO_FULL_SCALE_DPS, MOUNT, THRESHOLD_DEG, WINDOW_S};
use sp2_core::machine::stewart::kin::{CrankIK, DEG};
use sp2_core::machine::stewart::{GyroAlarm, ImuFeed};
use sp2_daemon::rig::parse_rig_json;

const TICK: f64 = 1.0 / 800.0;
/// The alarm must come this long after a slip's start at the latest.
const WITHIN_S: f64 = 0.1;

struct Fixture {
    ik: CrankIK,
    range: ImuLine,
    from_s: f64,
    to_s: f64,
    imu: Vec<(f64, ImuLine)>,
    reads: Vec<Vec<(f64, f64, f64)>>,
    slips: Vec<Slip>,
}

struct Slip {
    name: String,
    dur_ms: i64,
    onset_s: f64,
    rot_deg: f64,
    first: usize,
    rate: Vec<[f64; 3]>,
}

fn load() -> Fixture {
    let path = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../testdata/gyro_replay.json");
    let doc: Value = serde_json::from_str(&std::fs::read_to_string(path).unwrap()).unwrap();
    let s = |v: &Value| v.as_f64().unwrap() * 1e-6;
    Fixture {
        ik: parse_rig_json(&doc["rig"].to_string()).unwrap(),
        range: parse(doc["range_line"].as_str().unwrap()).unwrap(),
        from_s: s(&doc["from_us"]),
        to_s: s(&doc["to_us"]),
        imu: doc["imu"]
            .as_array()
            .unwrap()
            .iter()
            .map(|r| (s(&r[0]), parse(r[1].as_str().unwrap()).unwrap()))
            .collect(),
        reads: doc["reads"]
            .as_array()
            .unwrap()
            .iter()
            .map(|leg| {
                leg.as_array()
                    .unwrap()
                    .iter()
                    .map(|r| (s(&r[0]), s(&r[1]), s(&r[2])))
                    .collect()
            })
            .collect(),
        slips: doc["slips"]
            .as_array()
            .unwrap()
            .iter()
            .map(|v| Slip {
                name: v["name"].as_str().unwrap().to_string(),
                dur_ms: v["dur_ms"].as_i64().unwrap(),
                onset_s: s(&v["onset_us"]),
                rot_deg: v["rot_deg"].as_f64().unwrap(),
                first: v["first_sample"].as_u64().unwrap() as usize,
                rate: v["rate_urad_s"]
                    .as_array()
                    .unwrap()
                    .iter()
                    .map(|r| core::array::from_fn(|i| r[i].as_f64().unwrap() * 1e-6))
                    .collect(),
            })
            .collect(),
    }
}

fn inverse(m: &[[f64; 3]; 3]) -> [[f64; 3]; 3] {
    let c = |r: usize, k: usize| {
        m[(r + 1) % 3][(k + 1) % 3] * m[(r + 2) % 3][(k + 2) % 3]
            - m[(r + 1) % 3][(k + 2) % 3] * m[(r + 2) % 3][(k + 1) % 3]
    };
    let det = m[0][0] * c(0, 0) + m[0][1] * c(0, 1) + m[0][2] * c(0, 2);
    core::array::from_fn(|i| core::array::from_fn(|j| c(j, i) / det))
}

/// What the replay did: the first alarm (s, residual deg), the largest residual the alarm held while watching, and the states it passed through.
#[derive(Default)]
struct Outcome {
    alarm: Option<(f64, f64)>,
    peak_deg: f64,
    blind: Vec<(f64, Blind)>,
    watching_from: Option<f64>,
}

impl Fixture {
    /// Replays the stretch at the engine's 800 Hz: the lines and reads that had arrived by each tick, the gyro's counts plus `slip`'s plate rate,
    /// none of the lines in `cut` (s from, s to).
    fn replay(&self, slip: Option<&Slip>, cut: Option<(f64, f64)>) -> Outcome {
        let back = inverse(&MOUNT);
        let per_count = f64::from(GYRO_FULL_SCALE_DPS) * DEG / 32768.0;
        let mut alarm = GyroAlarm::new(ClockModel::new(RISE, PLAY_REBASE));
        let ImuLine::GyroRange { dps } = self.range else {
            panic!("the fixture's range line is not a range answer")
        };
        alarm.feed(ImuFeed::GyroRange { dps }, true);
        let (mut next_imu, mut next_read) = (0, [0usize; AXES]);
        let mut out = Outcome::default();
        let mut now = self.from_s;
        let mut last_state = None;
        while now < self.to_s {
            while next_imu < self.imu.len() && self.imu[next_imu].0 <= now {
                let (rx, line) = self.imu[next_imu];
                let k = next_imu;
                next_imu += 1;
                if cut.is_some_and(|(a, b)| rx >= a && rx < b) {
                    continue;
                }
                let ImuLine::Sample { mut gyro, stamp_s } = line else {
                    continue;
                };
                if let Some(s) = slip.filter(|s| k >= s.first && k - s.first < s.rate.len()) {
                    let r = s.rate[k - s.first];
                    for (i, g) in gyro.iter_mut().enumerate() {
                        let d: f64 = (0..3).map(|j| back[i][j] * r[j]).sum::<f64>() / per_count;
                        *g = (f64::from(*g) + d).round() as i16;
                    }
                }
                alarm.feed(
                    ImuFeed::Sample {
                        gyro,
                        stamp_s,
                        rx_link_s: rx,
                    },
                    true,
                );
            }
            let (mut t, mut q) = ([f64::NAN; AXES], [f64::NAN; AXES]);
            for leg in 0..AXES {
                while next_read[leg] < self.reads[leg].len()
                    && self.reads[leg][next_read[leg]].0 <= now
                {
                    (t[leg], q[leg]) = {
                        let r = self.reads[leg][next_read[leg]];
                        (r.1, r.2)
                    };
                    next_read[leg] += 1;
                }
            }
            alarm.reads(&t, &q);
            let trip = alarm.advance(&self.ik, now, true);
            let state = alarm.state();
            if last_state != Some(state) {
                if let GyroState::Blind(why) = state {
                    out.blind.push((now, why));
                }
                if state == GyroState::Watching && out.watching_from.is_none() {
                    out.watching_from = Some(now);
                }
                last_state = Some(state);
            }
            if state == GyroState::Watching {
                out.peak_deg = out.peak_deg.max(alarm.resid_deg());
            }
            if let Some(trip) = trip {
                out.alarm = Some((now, trip.resid_deg));
                return out;
            }
            now += TICK;
        }
        out
    }
}

#[test]
fn the_clean_stretch_is_watched_and_never_alarms() {
    let fx = load();
    let out = fx.replay(None, None);
    assert_eq!(out.alarm, None, "peak {:.2} deg", out.peak_deg);
    let from = out.watching_from.expect("watching");
    assert!(
        from - fx.from_s >= WINDOW_S,
        "watching after {}",
        from - fx.from_s
    );
    assert!(
        out.peak_deg < 0.9 * THRESHOLD_DEG,
        "the clean peak {:.2} deg is within 10 % of the threshold {THRESHOLD_DEG}",
        out.peak_deg
    );
}

#[test]
fn a_three_tooth_crank_slip_alarms_within_100_ms_for_slips_of_10_to_100_ms() {
    let fx = load();
    assert!(!fx.slips.is_empty());
    let mut missed = Vec::new();
    for s in &fx.slips {
        let out = fx.replay(Some(s), None);
        match out.alarm {
            Some((t, _)) if t >= s.onset_s && t - s.onset_s <= WITHIN_S => {}
            other => missed.push(format!(
                "{} {} ms at {:.2} s ({:.2} deg of plate): {other:?}",
                s.name,
                s.dur_ms,
                s.onset_s - fx.from_s,
                s.rot_deg
            )),
        }
    }
    assert!(
        missed.is_empty(),
        "not caught in 100 ms:\n{}",
        missed.join("\n")
    );
}

#[test]
fn a_gap_of_half_a_second_leaves_it_blind_and_it_never_alarms_across_it() {
    let fx = load();
    let cut = (fx.from_s + 2.0, fx.from_s + 2.0 + WINDOW_S);
    let out = fx.replay(None, Some(cut));
    assert_eq!(out.alarm, None);
    assert!(
        out.blind
            .iter()
            .any(|&(t, why)| why == Blind::Gap && t >= cut.0),
        "{:?}",
        out.blind
    );
    let back = out.watching_from.expect("watching");
    assert!(back > fx.from_s);
    for s in fx
        .slips
        .iter()
        .filter(|s| s.onset_s >= cut.0 && s.onset_s < cut.1)
    {
        let out = fx.replay(Some(s), Some(cut));
        assert_eq!(out.alarm, None, "{} alarmed inside a blind window", s.name);
    }
}
