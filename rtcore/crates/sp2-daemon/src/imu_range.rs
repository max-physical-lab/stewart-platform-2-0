//! The plate IMU's stream, kept on by the daemon at [`RATE_COMMAND`]'s rate and at the ranges the moving-gyro alarm reads its counts at (#1617).
//! The ESP holds both until it restarts, then it is silent. One rule covers a new connection, a power cut, a `boot` line that got lost and
//! anyone's `imu 0`: the daemon asks for both as a connection to the board begins and as the ESP says it restarted, and again every
//! [`RETRY_S`] while the answer is missing or names another full scale, or no sample has come for [`RETRY_S`]. A stream that runs is never
//! asked for: the ESP stands still for 30 ms on every `imu cfg`.

use sp2_core::imu::{ImuLine, RANGE_COMMAND, RATE_COMMAND, parse};
use sp2_core::machine::stewart::gyro::GYRO_FULL_SCALE_DPS;
use sp2_core::wire::{AuxCmd, WireMsg, encode};

use crate::serial_port::PortFd;

/// Between two asks, and how long the stream may be silent before one (s).
pub const RETRY_S: f64 = 2.0;

#[derive(Debug)]
pub struct ImuRange {
    confirmed: bool,
    asked_at: f64,
    sample_at: f64,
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
            sample_at: f64::NEG_INFINITY,
        }
    }

    /// A line the ESP sent, read at time `now`: a sample says the stream runs, its answer to the ask (or to anyone's `imu cfg`) says what the
    /// sensor is set to, and a restart says it is not.
    pub fn heard(&mut self, text: &str, now: f64) {
        match parse(text) {
            Some(ImuLine::Sample { .. }) => self.sample_at = now,
            Some(ImuLine::GyroRange { dps }) => self.confirmed = dps == GYRO_FULL_SCALE_DPS,
            Some(ImuLine::Restarted) => {
                self.confirmed = false;
                self.asked_at = f64::NEG_INFINITY;
            }
            None => {}
        }
    }

    /// Whether to ask at time `now`; true counts as an ask, and only an answer from now on counts: an ESP that was silent may have restarted.
    pub fn due(&mut self, now: f64) -> bool {
        let running = self.confirmed && now - self.sample_at < RETRY_S;
        let due = !running && now - self.asked_at >= RETRY_S;
        if due {
            self.asked_at = now;
            self.confirmed = false;
        }
        due
    }
}

/// The AUX frame the G474 forwards to the ESP as `line`.
pub fn ask_frame(seq: u16, line: &str) -> Result<Vec<u8>, String> {
    encode(&WireMsg::Aux(AuxCmd {
        seq,
        text: line.to_string(),
    }))
    .map_err(|e| format!("{line} not encoded: {}", e.0))
}

/// Writes the ask: the ranges, then the rate. The REPLYs are not waited for and make no event: the ESP's answer and its samples are what
/// confirm it, and a refusal (no ESP link, queue full) leaves it unconfirmed, which the alarm says (`GyroState::Blind`) and the next ask retries.
pub fn write_ask(port: &PortFd, seq: &mut u16) -> Result<(), String> {
    for line in [RANGE_COMMAND, RATE_COMMAND] {
        *seq = seq.wrapping_add(1);
        port.write_all_bounded(&ask_frame(*seq, line)?, 80)
            .map_err(|e| format!("write {line}: {e}"))?;
    }
    Ok(())
}

#[cfg(all(test, machine = "stewart"))]
mod tests {
    #![allow(clippy::unwrap_used)]
    use super::*;
    use sp2_core::wire::Decoder;

    const ANSWER: &str = "ok imu accel=4g gyro=500dps dlpf=3";
    const SAMPLE: &str = "imu 1 2 3 4 5 6 7 0123456";

    /// Asked at 0 s, answered, its stream running until `end` s.
    fn running(end: f64) -> ImuRange {
        let mut r = ImuRange::new();
        assert!(r.due(0.0), "a new connection did not ask at once");
        r.heard(ANSWER, 0.0);
        r.heard(SAMPLE, end);
        r
    }

    #[test]
    fn a_new_connection_asks_at_once_and_again_after_the_retry_until_it_is_answered_and_runs() {
        let mut r = ImuRange::new();
        assert!(r.due(0.0));
        assert!(!r.due(RETRY_S - 0.1), "asked again before the retry");
        assert!(r.due(RETRY_S));
        r.heard(SAMPLE, 2.0 * RETRY_S);
        assert!(r.due(2.0 * RETRY_S), "samples at an unknown range passed");
        r.heard(ANSWER, 2.0 * RETRY_S);
        assert!(!r.due(3.0 * RETRY_S - 0.1), "asked while the stream runs");
    }

    #[test]
    fn a_stream_that_fell_silent_is_asked_for_after_the_retry_and_again_until_it_is_back() {
        let mut r = running(100.0);
        assert!(!r.due(100.0 + RETRY_S - 0.1), "asked while the stream runs");
        assert!(r.due(100.0 + RETRY_S), "a silent stream was not asked for");
        assert!(
            !r.due(100.0 + 2.0 * RETRY_S - 0.1),
            "asked before the retry"
        );
        assert!(r.due(100.0 + 2.0 * RETRY_S));
        r.heard(SAMPLE, 100.0 + 3.0 * RETRY_S);
        assert!(
            r.due(100.0 + 3.0 * RETRY_S),
            "the answer from before the silence passed"
        );
        r.heard(ANSWER, 100.0 + 3.0 * RETRY_S);
        r.heard(SAMPLE, 100.0 + 4.0 * RETRY_S);
        assert!(!r.due(100.0 + 4.0 * RETRY_S));
    }

    #[test]
    fn an_answer_with_another_full_scale_is_asked_again() {
        let mut r = running(RETRY_S);
        r.heard("ok imu accel=2g gyro=250dps dlpf=0", RETRY_S);
        assert!(r.due(RETRY_S));
        r.heard(ANSWER, RETRY_S);
        assert!(!r.due(2.0 * RETRY_S - 0.1));
    }

    #[test]
    fn the_esps_restart_takes_the_answer_back_and_asks_at_once() {
        let mut r = running(1.0);
        assert!(!r.due(1.0));
        r.heard("boot", 1.0);
        assert!(r.due(1.0), "a restarted ESP was not asked at once");
        r.heard("rebooting", 1.0);
        assert!(r.due(1.0));
    }

    #[test]
    fn other_lines_change_nothing() {
        let mut r = ImuRange::new();
        r.due(0.0);
        for line in ["pong 12", "ok imu rate=200", "imu none (no ack at 0x68)"] {
            r.heard(line, 1.0);
        }
        assert!(!r.due(1.0));
        assert!(r.due(RETRY_S));
    }

    #[test]
    fn the_ask_is_its_line_in_an_aux_frame() {
        let mut dec = Decoder::new();
        let got = dec.feed(&ask_frame(9, RANGE_COMMAND).unwrap());
        assert!(
            matches!(&got[..], [WireMsg::Aux(a)] if a.seq == 9 && a.text == RANGE_COMMAND),
            "{got:?}"
        );
    }
}
