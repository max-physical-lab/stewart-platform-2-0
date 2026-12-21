//! The plate IMU's ranges, kept by the daemon (#1617): the moving-gyro alarm reads the gyro's counts at one full scale, and the ESP holds the
//! ranges it was last told until it restarts. The daemon sends that line (`sp2_core::imu::RANGE_COMMAND`) on its own: it asks when a
//! connection to the board begins, again when the ESP says it restarted, and every [`RETRY_S`] until the ESP answers with the full scale the
//! alarm reads at. Nothing is asked while the answer stands: the ESP re-initialises the sensor on every `imu cfg`.
//! The host's IMU recorders send the same line before they stream (that is how a hub that connects later learns the answer).

use sp2_core::engine::gyro::GYRO_FULL_SCALE_DPS;
use sp2_core::imu::{ImuLine, RANGE_COMMAND, parse};
use sp2_core::wire::{AuxCmd, WireMsg, encode};

use crate::serial_port::PortFd;

/// Between two asks that were not answered with the wanted range (s).
pub const RETRY_S: f64 = 2.0;

#[derive(Debug)]
pub struct ImuRange {
    confirmed: bool,
    asked_at: f64,
}

impl Default for ImuRange {
    fn default() -> Self {
        Self::new()
    }
}

impl ImuRange {
    /// A connection that has not asked yet.
    pub fn new() -> Self {
        Self {
            confirmed: false,
            asked_at: f64::NEG_INFINITY,
        }
    }

    /// A line the ESP sent: its answer to the ask (or to anyone's `imu cfg`) says what the sensor is set to, and a restart says it is not.
    pub fn heard(&mut self, text: &str) {
        match parse(text) {
            Some(ImuLine::GyroRange { dps }) => self.confirmed = dps == GYRO_FULL_SCALE_DPS,
            Some(ImuLine::Restarted) => {
                self.confirmed = false;
                self.asked_at = f64::NEG_INFINITY;
            }
            _ => {}
        }
    }

    /// Whether to ask at time `now`; true counts as an ask.
    pub fn due(&mut self, now: f64) -> bool {
        let due = !self.confirmed && now - self.asked_at >= RETRY_S;
        if due {
            self.asked_at = now;
        }
        due
    }
}

/// The AUX frame the G474 forwards to the ESP as the range line.
pub fn ask_frame(seq: u16) -> Result<Vec<u8>, String> {
    encode(&WireMsg::Aux(AuxCmd {
        seq,
        text: RANGE_COMMAND.to_string(),
    }))
    .map_err(|e| format!("imu cfg not encoded: {}", e.0))
}

/// Writes the ask. Its REPLY is not waited for: the ESP's answer line is what confirms it, and a refusal (no ESP link, queue full) leaves the
/// range unconfirmed, which the alarm says (`GyroState::Blind(Range)`) and the next ask retries.
pub fn write_ask(port: &PortFd, seq: &mut u16) -> Result<(), String> {
    *seq = seq.wrapping_add(1);
    port.write_all_bounded(&ask_frame(*seq)?, 80)
        .map_err(|e| format!("write imu cfg: {e}"))
}

#[cfg(test)]
mod tests {
    #![allow(clippy::unwrap_used)]
    use super::*;
    use sp2_core::wire::Decoder;

    const ANSWER: &str = "ok imu accel=4g gyro=500dps dlpf=3";

    #[test]
    fn a_new_connection_asks_at_once_and_again_after_the_retry_until_it_is_answered() {
        let mut r = ImuRange::new();
        assert!(r.due(0.0));
        assert!(!r.due(RETRY_S - 0.1), "asked again before the retry");
        assert!(r.due(RETRY_S));
        r.heard(ANSWER);
        assert!(!r.due(10.0 * RETRY_S), "asked while the answer stands");
    }

    #[test]
    fn an_answer_with_another_full_scale_is_asked_again() {
        let mut r = ImuRange::new();
        assert!(r.due(0.0));
        r.heard("ok imu accel=2g gyro=250dps dlpf=0");
        assert!(r.due(RETRY_S));
        r.heard(ANSWER);
        assert!(!r.due(2.0 * RETRY_S));
        r.heard("ok imu accel=4g gyro=1000dps dlpf=3");
        assert!(r.due(3.0 * RETRY_S));
    }

    #[test]
    fn the_esps_restart_takes_the_answer_back_and_asks_at_once() {
        let mut r = ImuRange::new();
        r.due(0.0);
        r.heard(ANSWER);
        assert!(!r.due(1.0));
        r.heard("boot");
        assert!(r.due(1.0), "a restarted ESP was not asked at once");
        r.heard("rebooting");
        assert!(r.due(1.0));
    }

    #[test]
    fn other_lines_change_nothing() {
        let mut r = ImuRange::new();
        r.due(0.0);
        r.heard("pong 12");
        r.heard("ok imu rate=200");
        r.heard("imu 1 2 3 4 5 6 7 0123456");
        assert!(!r.due(1.0));
        assert!(r.due(RETRY_S));
    }

    #[test]
    fn the_ask_is_the_range_line_in_an_aux_frame() {
        let mut dec = Decoder::new();
        let got = dec.feed(&ask_frame(9).unwrap());
        assert!(
            matches!(&got[..], [WireMsg::Aux(a)] if a.seq == 9 && a.text == RANGE_COMMAND),
            "{got:?}"
        );
    }
}
