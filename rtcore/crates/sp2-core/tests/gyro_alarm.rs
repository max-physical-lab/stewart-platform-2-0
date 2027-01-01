//! The moving-gyro alarm's states at engine level (#1617): what it says when it is not driven, when the gyro's range is not confirmed, when the
//! encoders' reads stop and when the gyro's samples stop, and that a still machine with a still gyro is watched without an alarm.
#![cfg(machine = "stewart")]
#![allow(clippy::unwrap_used, clippy::expect_used)]

mod common;

use common::symmetric_ik;
use sp2_core::AXES;
use sp2_core::ZERO_POSE;
use sp2_core::clock::ClockModel;
use sp2_core::engine::{Blind, GyroState};
use sp2_core::fw_cfg::{PLAY_REBASE, RISE};
use sp2_core::machine::stewart::gyro::{
    BIAS_RAD_S, BLIND_TELL_S, FRAME_STEP_RAD, GYRO_FULL_SCALE_DPS,
};
use sp2_core::machine::stewart::kin::{CrankIK, DEG};
use sp2_core::machine::stewart::{GyroAlarm, ImuFeed};

const TICK: f64 = 1.0 / 800.0;
const SAMPLE: f64 = 0.005;

struct Rig {
    ik: CrankIK,
    q: [f64; AXES],
    alarm: GyroAlarm,
    now: f64,
    n: u32,
}

impl Rig {
    fn new() -> Self {
        let ik = symmetric_ik();
        let q = ik.solve(&ZERO_POSE, None, None).unwrap();
        Self {
            ik,
            q,
            alarm: GyroAlarm::new(ClockModel::new(RISE, PLAY_REBASE)),
            now: 10.0,
            n: 0,
        }
    }

    fn range(&mut self, dps: u32) {
        self.alarm.feed(ImuFeed::GyroRange { dps }, true);
    }

    /// `secs` of ticks, a gyro sample (at its bias, give or take a count) and a read of every leg each `SAMPLE` s while `imu` and `reads` say so,
    /// the plate still.
    fn run(&mut self, secs: f64, imu: bool, reads: bool, armed: bool) -> Option<f64> {
        let end = self.now + secs;
        let mut next = self.now;
        while self.now < end {
            if self.now >= next {
                next += SAMPLE;
                if imu {
                    self.n += 1;
                    let per_count = f64::from(GYRO_FULL_SCALE_DPS) * DEG / 32768.0;
                    let rest: [i16; 3] =
                        core::array::from_fn(|i| (BIAS_RAD_S[i] / per_count).round() as i16);
                    self.alarm.feed(
                        ImuFeed::Sample {
                            gyro: [rest[0] + (self.n % 2) as i16, rest[1], rest[2]],
                            stamp_s: (self.now % 100.0 * 1e5).floor() * 1e-5,
                            rx_link_s: self.now,
                        },
                        armed,
                    );
                }
                if reads {
                    self.alarm.reads(&[self.now - 0.002; AXES], &self.q);
                }
            }
            if let Some(trip) = self.alarm.advance(&self.ik, self.now, armed) {
                return Some(trip.resid_deg);
            }
            self.now += TICK;
        }
        None
    }
}

#[test]
fn a_machine_that_is_not_driven_is_idle_and_compares_nothing() {
    let mut rig = Rig::new();
    rig.range(GYRO_FULL_SCALE_DPS);
    assert_eq!(rig.run(1.0, true, true, false), None);
    assert_eq!(rig.alarm.state(), GyroState::Idle);
    assert!(rig.alarm.resid_deg().is_nan());
}

#[test]
fn a_gyro_range_nobody_confirmed_blinds_it_and_says_so() {
    let mut rig = Rig::new();
    assert_eq!(rig.run(1.0, true, true, true), None);
    assert_eq!(rig.alarm.state(), GyroState::Blind(Blind::Range));
    rig.range(250);
    assert_eq!(rig.run(0.1, true, true, true), None);
    assert_eq!(rig.alarm.state(), GyroState::Blind(Blind::Range));
}

#[test]
fn a_still_plate_is_watched_after_one_whole_window_and_does_not_alarm() {
    let mut rig = Rig::new();
    rig.range(GYRO_FULL_SCALE_DPS);
    assert_eq!(rig.run(0.3, true, true, true), None);
    assert_eq!(rig.alarm.state(), GyroState::Blind(Blind::Filling));
    assert_eq!(rig.run(1.0, true, true, true), None);
    assert_eq!(rig.alarm.state(), GyroState::Watching);
    assert!(rig.alarm.resid_deg().is_finite());
}

#[test]
fn encoder_reads_that_stop_blind_it() {
    let mut rig = Rig::new();
    rig.range(GYRO_FULL_SCALE_DPS);
    assert_eq!(rig.run(1.0, true, true, true), None);
    assert_eq!(rig.run(0.5, true, false, true), None);
    assert_eq!(rig.alarm.state(), GyroState::Blind(Blind::Encoders));
}

#[test]
fn a_gyro_that_goes_silent_blinds_it_and_it_must_refill_when_it_returns() {
    let mut rig = Rig::new();
    rig.range(GYRO_FULL_SCALE_DPS);
    assert_eq!(rig.run(1.0, true, true, true), None);
    assert_eq!(rig.alarm.state(), GyroState::Watching);
    assert_eq!(rig.run(0.5, false, true, true), None);
    assert_eq!(rig.alarm.state(), GyroState::Blind(Blind::Silent));
    assert_eq!(rig.run(0.3, true, true, true), None);
    assert_ne!(rig.alarm.state(), GyroState::Watching);
    assert_eq!(rig.run(0.5, true, true, true), None);
    assert_eq!(rig.alarm.state(), GyroState::Watching);
}

#[test]
fn leaving_the_driven_state_forgets_the_window() {
    let mut rig = Rig::new();
    rig.range(GYRO_FULL_SCALE_DPS);
    assert_eq!(rig.run(1.0, true, true, true), None);
    assert_eq!(rig.run(0.1, true, true, false), None);
    assert_eq!(rig.alarm.state(), GyroState::Idle);
    assert_eq!(rig.run(0.3, true, true, true), None);
    assert_ne!(rig.alarm.state(), GyroState::Watching);
}

#[test]
fn a_blind_that_outlasts_a_gap_and_its_refill_is_told_once_with_its_cause_and_start() {
    let mut rig = Rig::new();
    let armed_at = rig.now;
    assert_eq!(rig.run(BLIND_TELL_S - 0.1, true, true, true), None);
    assert_eq!(rig.alarm.blinds(), 0, "told before it had lasted a refill");
    assert_eq!(rig.run(0.3, true, true, true), None);
    assert_eq!(rig.alarm.blinds(), 1);
    let note = rig.alarm.last_blind().unwrap();
    assert_eq!(note.cause, Blind::Range);
    assert!((note.since_link_s - armed_at).abs() < 0.01, "{note:?}");
    assert!(note.blind_s >= BLIND_TELL_S && note.blind_s < BLIND_TELL_S + 0.01);
    assert_eq!(rig.run(3.0, true, true, true), None);
    assert_eq!(
        rig.alarm.blinds(),
        1,
        "one blind is told once, not each tick"
    );
}

#[test]
fn one_gap_and_the_refill_after_it_are_not_told() {
    let mut rig = Rig::new();
    rig.range(GYRO_FULL_SCALE_DPS);
    assert_eq!(rig.run(1.0, true, true, true), None);
    assert_eq!(rig.run(0.1, false, true, true), None);
    assert_eq!(rig.run(1.0, true, true, true), None);
    assert_eq!(rig.alarm.state(), GyroState::Watching);
    assert_eq!(rig.alarm.blinds(), 0);
}

#[test]
fn a_second_blind_after_watching_is_told_again() {
    let mut rig = Rig::new();
    rig.range(GYRO_FULL_SCALE_DPS);
    assert_eq!(rig.run(1.0, true, true, true), None);
    assert_eq!(rig.run(BLIND_TELL_S + 0.2, false, true, true), None);
    assert_eq!(rig.alarm.blinds(), 1);
    assert_eq!(rig.alarm.last_blind().unwrap().cause, Blind::Silent);
    assert_eq!(rig.run(1.5, true, true, true), None);
    assert_eq!(rig.alarm.state(), GyroState::Watching);
    assert_eq!(rig.run(BLIND_TELL_S + 0.2, false, true, true), None);
    assert_eq!(rig.alarm.blinds(), 2);
}

#[test]
fn the_esp_restarting_takes_the_confirmed_range_back() {
    let mut rig = Rig::new();
    rig.range(GYRO_FULL_SCALE_DPS);
    assert_eq!(rig.run(1.0, true, true, true), None);
    assert_eq!(rig.alarm.state(), GyroState::Watching);
    rig.alarm.feed(ImuFeed::Restarted, true);
    assert_eq!(rig.run(0.1, true, true, true), None);
    assert_eq!(rig.alarm.state(), GyroState::Blind(Blind::Range));
    rig.range(GYRO_FULL_SCALE_DPS);
    assert_eq!(rig.run(1.0, true, true, true), None);
    assert_eq!(rig.alarm.state(), GyroState::Watching);
}

#[test]
fn a_step_of_the_plates_frame_refills_the_window_and_a_drift_does_not() {
    let mut rig = Rig::new();
    rig.range(GYRO_FULL_SCALE_DPS);
    rig.alarm.frame(&[0.0; AXES]);
    assert_eq!(rig.run(1.0, true, true, true), None);
    assert_eq!(rig.alarm.state(), GyroState::Watching);
    rig.alarm.frame(&[0.5 * FRAME_STEP_RAD; AXES]);
    assert_eq!(rig.run(0.05, true, true, true), None);
    assert_eq!(rig.alarm.state(), GyroState::Watching, "a drift refilled");
    rig.alarm.frame(&[1.6 * FRAME_STEP_RAD; AXES]);
    assert_eq!(rig.run(0.05, true, true, true), None);
    assert_eq!(rig.alarm.state(), GyroState::Blind(Blind::Filling));
    assert_eq!(rig.run(1.0, true, true, true), None);
    assert_eq!(rig.alarm.state(), GyroState::Watching);
}
