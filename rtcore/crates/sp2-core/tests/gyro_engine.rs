//! The moving-gyro alarm as the engine runs it (#1617): `ControlEngine::step` with the ESP's lines through `feed_imu` and the encoders' reads in the
//! STATUS frames. A plate that turns while the cranks stand still stops the machine through the guard path (`trip_on`, `power_stop`); a model
//! change of the crank-to-plate offset is not that rotation and only refills the window.
#![cfg(machine = "stewart")]
#![allow(clippy::unwrap_used, clippy::expect_used)]

mod common;

use common::symmetric_ik;
use sp2_core::AXES;
use sp2_core::ZERO_POSE;
use sp2_core::engine::*;
use sp2_core::machine::stewart::ImuFeed;
use sp2_core::machine::stewart::gyro::{
    BIAS_RAD_S, FRAME_STEP_RAD, GYRO_FULL_SCALE_DPS, MOUNT, THRESHOLD_DEG, WINDOW_S,
};
use sp2_core::machine::stewart::kin::DEG;
use sp2_core::safety::GuardTrip;
use sp2_core::wire::{BoardState, DriveState, QOK_ALL};

const DT: f64 = 1.0 / 800.0;
const SAMPLE: f64 = 0.005;

fn inverse(m: &[[f64; 3]; 3]) -> [[f64; 3]; 3] {
    let c = |r: usize, k: usize| {
        m[(r + 1) % 3][(k + 1) % 3] * m[(r + 2) % 3][(k + 2) % 3]
            - m[(r + 1) % 3][(k + 2) % 3] * m[(r + 2) % 3][(k + 1) % 3]
    };
    let det = m[0][0] * c(0, 0) + m[0][1] * c(0, 1) + m[0][2] * c(0, 2);
    core::array::from_fn(|i| core::array::from_fn(|j| c(j, i) / det))
}

/// The counts a plate turning at `rate` (rad/s, plate frame) reads, bias included.
fn counts(rate: [f64; 3]) -> [i16; 3] {
    let back = inverse(&MOUNT);
    let per_count = f64::from(GYRO_FULL_SCALE_DPS) * DEG / 32768.0;
    core::array::from_fn(|i| {
        let g = (0..3).map(|k| back[i][k] * rate[k]).sum::<f64>() + BIAS_RAD_S[i];
        (g / per_count).round() as i16
    })
}

fn status(seq: u16, state: BoardState, t: f64, q: [f64; AXES]) -> StatusSnapshot {
    StatusSnapshot {
        seq,
        board_state: state,
        drives: [if state == BoardState::On {
            DriveState::On
        } else {
            DriveState::Off
        }; AXES],
        clearable: false,
        now_s: t,
        off_s: 0.0,
        t_s: [t; AXES],
        q_rad: q,
        qok: QOK_ALL,
        tgt: seq,
        ack: 0,
        cfg: 1,
        fw: 1,
        back_mask: None,
    }
}

/// The engine on at the rest pose, the board holding the angle it was sent, and the plate IMU's lines fed as the daemon feeds them.
struct Bench {
    eng: ControlEngine,
    q: [f64; AXES],
    seq: u16,
    t: f64,
    next_sample: f64,
    n: u32,
}

impl Bench {
    fn on() -> Self {
        let ik = symmetric_ik();
        let q = ik.solve(&ZERO_POSE, None, None).unwrap();
        let mut b = Self {
            eng: ControlEngine::new(ik, None, 800.0, 4096),
            q,
            seq: 0,
            t: 10.0,
            next_sample: 10.0,
            n: 0,
        };
        for state in [BoardState::Off, BoardState::Off] {
            b.step(state, None);
        }
        for _ in 0..2 {
            b.step(BoardState::On, None);
        }
        assert_eq!(b.eng.state, MachineState::On);
        b
    }

    /// One tick; a sample of the gyro every `SAMPLE` s at `plate_rate` (None: no IMU line this tick).
    fn step(&mut self, state: BoardState, plate_rate: Option<[f64; 3]>) -> TickOutput {
        self.t += DT;
        if let Some(rate) = plate_rate
            && self.t >= self.next_sample
        {
            self.next_sample += SAMPLE;
            self.n += 1;
            let mut gyro = counts(rate);
            gyro[0] += (self.n % 2) as i16;
            self.eng.feed_imu(ImuFeed::Sample {
                gyro,
                stamp_s: (self.t % 100.0 * 1e5).floor() * 1e-5,
                rx_link_s: self.t,
            });
        }
        let st = status(self.seq, state, self.t, self.q);
        self.seq = self.seq.wrapping_add(1);
        let out = self.eng.step(TickInput {
            t: self.t,
            link_t: self.t,
            link_up: true,
            status: Some(st),
            emergency_stop: false,
        });
        if let Some(sent) = out.send_q {
            self.q = sent;
        }
        out
    }

    fn run(&mut self, secs: f64, plate_rate: Option<[f64; 3]>) -> Vec<TickOutput> {
        let end = self.t + secs;
        let mut outs = Vec::new();
        while self.t < end {
            outs.push(self.step(BoardState::On, plate_rate));
        }
        outs
    }
}

#[test]
fn a_still_plate_on_still_cranks_is_watched_after_a_window_and_the_engine_does_not_trip() {
    let mut b = Bench::on();
    b.eng.feed_imu(ImuFeed::GyroRange {
        dps: GYRO_FULL_SCALE_DPS,
    });
    let outs = b.run(WINDOW_S + 0.7, Some([0.0; 3]));
    assert!(outs.iter().all(|o| o.tripped.is_none()), "tripped at rest");
    let last = outs.last().unwrap();
    assert_eq!(last.gyro_state, GyroState::Watching);
    assert!(last.gyro_resid_deg.is_finite() && last.gyro_resid_deg < 0.3);
}

#[test]
fn a_plate_that_turns_on_standing_cranks_trips_the_engine_and_stops_the_board() {
    let mut b = Bench::on();
    b.eng.feed_imu(ImuFeed::GyroRange {
        dps: GYRO_FULL_SCALE_DPS,
    });
    b.run(WINDOW_S + 0.7, Some([0.0; 3]));
    let turning = [0.0, 0.0, 2.0 * THRESHOLD_DEG * DEG / WINDOW_S];
    let outs = b.run(WINDOW_S, Some(turning));
    let first = outs
        .iter()
        .position(|o| o.tripped.is_some())
        .expect("the plate turned 2 thresholds a window and no trip came");
    let out = &outs[first];
    assert!(
        matches!(out.tripped, Some(GuardTrip::GyroResidual { resid_deg, .. }) if resid_deg > THRESHOLD_DEG),
        "{:?}",
        out.tripped
    );
    assert!(out.power_stop, "a gyro trip does not stop the board");
    assert!(out.send_q.is_none(), "a tripped tick still drove the board");
    assert_eq!(out.trips, 1);
    assert!(
        out.tripped.unwrap().to_string().contains("deg over"),
        "{}",
        out.tripped.unwrap()
    );
    let after = b.step(BoardState::On, Some(turning));
    assert!(after.tripped.is_some(), "the trip is not latched");
    assert!(after.send_q.is_none());
}

#[test]
fn a_gyro_range_nobody_confirmed_does_not_trip_the_engine_and_the_state_says_why() {
    let mut b = Bench::on();
    let turning = [0.0, 0.0, 2.0 * THRESHOLD_DEG * DEG / WINDOW_S];
    let outs = b.run(2.0 * WINDOW_S + 0.5, Some(turning));
    assert!(outs.iter().all(|o| o.tripped.is_none()));
    assert_eq!(
        outs.last().unwrap().gyro_state,
        GyroState::Blind(Blind::Range)
    );
}

#[test]
fn a_step_of_the_zero_error_while_driven_refills_the_window_and_does_not_trip() {
    let mut b = Bench::on();
    b.eng.feed_imu(ImuFeed::GyroRange {
        dps: GYRO_FULL_SCALE_DPS,
    });
    b.run(WINDOW_S + 0.7, Some([0.0; 3]));
    // A zero error that turns the plate by degrees the moment the engine takes it in; the plate itself did not turn.
    let cal = [0.05, -0.05, 0.05, -0.05, 0.05, -0.05];
    assert!(b.eng.apply_cmd(EngineCmd::SetCalZero(Some(cal))));
    let outs = b.run(0.1, Some([0.0; 3]));
    assert!(
        outs.iter().all(|o| o.tripped.is_none()),
        "a model change was taken for a rotation: {:?}",
        outs.iter().find_map(|o| o.tripped)
    );
    assert_eq!(
        outs.last().unwrap().gyro_state,
        GyroState::Blind(Blind::Filling)
    );
}

/// A zero error taken in while driven moves the trim reached (`cur`) at the ramp's pace and its target at once; the plate's real crank angle is the
/// read plus the target, so the alarm sees the new offset at once. A plate that did not turn then reads as a residual the size of that offset's turn.
#[test]
fn the_alarm_is_given_the_trims_target_not_the_trim_reached() {
    let mut b = Bench::on();
    b.eng.feed_imu(ImuFeed::GyroRange {
        dps: GYRO_FULL_SCALE_DPS,
    });
    b.run(WINDOW_S + 0.7, Some([0.0; 3]));
    let cal: [f64; 6] = [0.008, -0.008, 0.008, -0.008, 0.008, -0.008];
    assert!(cal.iter().all(|c| c.abs() < FRAME_STEP_RAD));
    assert!(b.eng.apply_cmd(EngineCmd::SetCalZero(Some(cal))));
    let outs = b.run(0.03, Some([0.0; 3]));
    let peak = outs
        .iter()
        .map(|o| o.gyro_resid_deg)
        .filter(|r| r.is_finite())
        .fold(0.0, f64::max);
    assert!(
        peak > 0.15,
        "a step of the zero error reached the alarm as it ramped: residual {peak} deg"
    );
    assert!(outs.iter().all(|o| o.tripped.is_none()));
}
