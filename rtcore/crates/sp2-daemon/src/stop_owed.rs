//! The stop the daemon still owes the board (#1425).
//!
//! A stop raised while the link is down, and the brake written on a link loss, reach the board only if the daemon sends
//! them again on a later connection. `StopOwed` keeps a stop owed until a fresh STATUS shows the board has taken it, or
//! until the board accepts a host power command sent after it. The stop is due once per connection. A reconnect never
//! clears it.
//!
//! Each stop the daemon writes carries its cause, and its outcome goes to the host as one `stop_outcome` event (`outcome`, #1303).

use std::sync::atomic::{AtomicU64, Ordering};

use sp2_core::AXES;
use sp2_core::wire::{BoardState, DriveState};

use crate::protocol::IpcEvent;

/// Why the daemon writes a stop to the board (#1303). It travels with the stop, from where it is decided to where it is written.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
#[repr(u8)]
pub enum StopCause {
    /// A client's Stop.
    Operator = 1,
    /// A client's session ended: it closed its socket, its socket failed, or it asked the daemon to shut down.
    ClientEof = 2,
    /// The board was found driving when the link came up (the handshake's stop).
    Connect = 3,
    /// The link went down, or the daemon shut down: the brake written as the port is let go, and the stop owed from it.
    LinkLoss = 4,
    /// A guard tripped in the rt tick (sp2-core engine `trip_on`).
    Trip = 5,
    /// The evidence an active recovery move runs on expired.
    Recovery = 6,
    /// The host held an active recovery move (its `hold` command).
    RecoveryHeld = 7,
}

/// One atomic stop decision: the low byte is its cause; the remaining bits identify one confirmed IPC request, or zero.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct StopSignal {
    pub cause: StopCause,
    pub token: u64,
}

impl From<StopCause> for StopSignal {
    fn from(cause: StopCause) -> Self {
        Self { cause, token: 0 }
    }
}

impl StopSignal {
    pub const MAX_TOKEN: u64 = u64::MAX >> 8;

    pub fn from_word(word: u64) -> Option<Self> {
        Some(Self {
            cause: StopCause::from_code(word & 0xff)?,
            token: word >> 8,
        })
    }

    pub fn raise_on(self, flag: &AtomicU64) -> bool {
        debug_assert!(self.token <= Self::MAX_TOKEN);
        let word = (self.token << 8) | self.cause as u64;
        flag.compare_exchange(0, word, Ordering::AcqRel, Ordering::Acquire)
            .is_ok()
    }
}

impl StopCause {
    const ALL: [Self; 7] = [
        Self::Operator,
        Self::ClientEof,
        Self::Connect,
        Self::LinkLoss,
        Self::Trip,
        Self::Recovery,
        Self::RecoveryHeld,
    ];

    /// The cause's name in the `stop_outcome` event: the host logs it as the row's `cause`.
    pub fn as_str(self) -> &'static str {
        match self {
            Self::Operator => "operator",
            Self::ClientEof => "client_eof",
            Self::Connect => "connect",
            Self::LinkLoss => "link_loss",
            Self::Trip => "trip",
            Self::Recovery => "recovery",
            Self::RecoveryHeld => "recovery_held",
        }
    }

    /// The cause a flag holds; 0, no stop raised, is None.
    pub fn from_code(code: u64) -> Option<Self> {
        Self::ALL.into_iter().find(|c| *c as u64 == code)
    }

    /// Raises a stop with this cause on a flag the rt or serial thread takes (`swap(0)`). A stop raised and not yet taken keeps its
    /// cause: the first decision names the one stop both lead to.
    pub fn raise_on(self, flag: &AtomicU64) {
        let _ = StopSignal {
            cause: self,
            token: 0,
        }
        .raise_on(flag);
    }
}

/// How a stop ended: the host logs `stop`, `stop_refused` or `stop_failed` for it (host/rtclient/machine.py).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum StopEnd {
    /// The board accepted it; or, for the brake written as the link goes down, which no reply can answer, it was written.
    Taken,
    /// The board answered it with a refusal.
    Refused,
    /// It was not written, or no reply came for it.
    Failed,
}

/// The `stop_outcome` event of one stop.
pub fn outcome(cause: StopCause, end: StopEnd, text: String) -> IpcEvent {
    IpcEvent::StopOutcome {
        cause: cause.as_str().to_string(),
        ok: end == StopEnd::Taken,
        refused: end == StopEnd::Refused,
        text,
        token: None,
    }
}

pub fn signal_outcome(signal: StopSignal, end: StopEnd, text: String) -> IpcEvent {
    let mut event = outcome(signal.cause, end, text);
    if let IpcEvent::StopOutcome { token, .. } = &mut event {
        *token = (signal.token != 0).then_some(signal.token);
    }
    event
}

/// The outcome of a stop the board answered: taken when its REPLY accepts it, refused otherwise, with the board's words.
pub fn answered(cause: StopCause, ok: bool, words: &str) -> IpcEvent {
    let (end, said) = if ok {
        (StopEnd::Taken, "accepted")
    } else {
        (StopEnd::Refused, "refused")
    };
    let text = if words.is_empty() {
        format!("the board {said} it")
    } else {
        format!("the board {said} it: {words}")
    };
    outcome(cause, end, text)
}

pub fn signal_answered(signal: StopSignal, ok: bool, words: &str) -> IpcEvent {
    let mut event = answered(signal.cause, ok, words);
    if let IpcEvent::StopOutcome { token, .. } = &mut event {
        *token = (signal.token != 0).then_some(signal.token);
    }
    event
}

/// A stop the board has not been seen to take, and whether the current connection still has to write it.
#[derive(Debug, Default, Clone, Copy, PartialEq, Eq)]
pub struct StopOwed {
    owed: bool,
    due: bool,
    /// The cause of the latest raise, while the stop is owed.
    cause: Option<StopCause>,
    token: u64,
}

impl StopOwed {
    /// A stop was raised: an operator's Stop, a client gone, a trip, or the brake written on a link loss. The latest raise names it.
    pub fn raise(&mut self, cause: StopCause) {
        self.raise_signal(StopSignal { cause, token: 0 });
    }

    pub fn raise_signal(&mut self, signal: StopSignal) {
        self.owed = true;
        self.due = true;
        self.cause = Some(signal.cause);
        self.token = signal.token;
    }

    /// The link is up again. A board that has already stopped releases the stop; otherwise it is due on this connection.
    pub fn connected(&mut self, board: BoardState, drives: &[DriveState; AXES]) {
        if self.owed && took(board, drives) {
            self.release();
        }
        self.due = self.owed;
    }

    /// A fresh STATUS. A board that has stopped releases the stop.
    pub fn observe(&mut self, board: BoardState, drives: &[DriveState; AXES]) {
        if self.owed && took(board, drives) {
            self.release();
        }
    }

    /// The board accepted a host power command other than Stop after the stop: the host has taken the board back.
    pub fn superseded(&mut self) {
        self.release();
    }

    fn release(&mut self) {
        *self = Self::default();
    }

    /// The stop was written on this connection.
    pub fn written(&mut self) {
        self.due = false;
    }

    /// Whether this connection has to write the stop now.
    pub fn is_due(&self) -> bool {
        self.due
    }

    /// The cause of the stop this connection has to write now, or None when none is due.
    pub fn due(&self) -> Option<StopCause> {
        if self.due { self.cause } else { None }
    }

    pub fn due_signal(&self) -> Option<StopSignal> {
        self.due().map(|cause| StopSignal {
            cause,
            token: self.token,
        })
    }

    /// Whether a stop is still owed.
    pub fn is_owed(&self) -> bool {
        self.owed
    }
}

/// A board has taken a stop once it is Stopped or Off, or once it is not driving: not On or Enabling, with no drive On.
/// Stopped is the braked, holding state a Stop asks for, and its drives stay On while they hold (fw_power.c, `power_stop`).
/// A fault still settling into Stopped has a drive On: it has not taken the stop yet (`fw_stop_settle`).
fn took(board: BoardState, drives: &[DriveState; AXES]) -> bool {
    if matches!(board, BoardState::Stopped | BoardState::Off) {
        return true;
    }
    !matches!(board, BoardState::On | BoardState::Enabling) && !drives.contains(&DriveState::On)
}

#[cfg(all(test, machine = "stewart"))]
mod tests {
    use super::*;

    const DRIVES_OFF: [DriveState; AXES] = [DriveState::Off; AXES];
    const DRIVES_ON: [DriveState; AXES] = [DriveState::On; AXES];

    #[test]
    fn a_raised_stop_is_due_until_written_and_stays_owed_until_the_board_takes_it() {
        let mut stop = StopOwed::default();
        stop.raise(StopCause::Operator);
        assert!(stop.is_due() && stop.is_owed());
        stop.written();
        assert!(!stop.is_due() && stop.is_owed());
        stop.observe(BoardState::Fault, &DRIVES_ON);
        assert!(
            stop.is_owed(),
            "a faulted board with drives on has not taken the stop"
        );
        stop.observe(BoardState::Fault, &DRIVES_OFF);
        assert_eq!(stop, StopOwed::default());
    }

    #[test]
    fn an_owed_stop_is_due_again_on_the_next_connection() {
        let mut stop = StopOwed::default();
        stop.raise(StopCause::Operator);
        stop.written();
        stop.connected(BoardState::Fault, &DRIVES_ON);
        assert!(stop.is_due() && stop.is_owed());
    }

    #[test]
    fn a_board_that_already_stopped_releases_the_stop_on_reconnect() {
        let mut stop = StopOwed::default();
        stop.raise(StopCause::Operator);
        stop.connected(BoardState::Off, &DRIVES_OFF);
        assert_eq!(stop, StopOwed::default());
    }

    #[test]
    fn a_board_still_on_or_with_a_drive_on_has_not_taken_the_stop() {
        assert!(!took(BoardState::On, &DRIVES_OFF));
        assert!(!took(BoardState::Enabling, &DRIVES_OFF));
        assert!(!took(BoardState::Booting, &DRIVES_ON));
        assert!(took(BoardState::Stopped, &DRIVES_OFF));
    }

    #[test]
    fn a_stopped_board_has_taken_the_stop_whatever_its_drives_hold() {
        assert!(took(BoardState::Stopped, &DRIVES_ON));
        assert!(took(BoardState::Stopped, &DRIVES_OFF));
        assert!(!took(BoardState::Fault, &DRIVES_ON));
    }

    #[test]
    fn the_due_stop_carries_the_cause_of_its_latest_raise_until_the_board_takes_it() {
        let mut stop = StopOwed::default();
        assert_eq!(stop.due(), None);
        stop.raise(StopCause::Operator);
        assert_eq!(stop.due(), Some(StopCause::Operator));
        stop.written();
        assert_eq!(
            stop.due(),
            None,
            "written on this connection: not due again on it"
        );
        stop.raise(StopCause::LinkLoss);
        stop.connected(BoardState::Fault, &DRIVES_ON);
        assert_eq!(
            stop.due(),
            Some(StopCause::LinkLoss),
            "the loss brake, owed across the outage, is due on the next connection as a link loss"
        );
        stop.observe(BoardState::Stopped, &DRIVES_ON);
        assert_eq!(stop, StopOwed::default());
    }

    #[test]
    fn a_cause_raised_on_a_flag_keeps_the_first_until_it_is_taken() {
        let flag = AtomicU64::new(0);
        assert_eq!(StopCause::from_code(0), None);
        StopCause::Operator.raise_on(&flag);
        StopCause::ClientEof.raise_on(&flag);
        assert_eq!(
            StopCause::from_code(flag.swap(0, Ordering::AcqRel)),
            Some(StopCause::Operator)
        );
        StopCause::ClientEof.raise_on(&flag);
        assert_eq!(
            StopCause::from_code(flag.swap(0, Ordering::AcqRel)),
            Some(StopCause::ClientEof)
        );
        for c in StopCause::ALL {
            assert_eq!(StopCause::from_code(c as u64), Some(c));
        }
    }

    #[test]
    fn an_operator_stop_coalesced_behind_a_trip_does_not_become_an_operator_outcome() {
        // A report of the retained trip cannot identify or answer the later operator request (#1585).
        let flag = AtomicU64::new(0);
        StopCause::Trip.raise_on(&flag);
        StopCause::Operator.raise_on(&flag);
        assert_eq!(
            StopCause::from_code(flag.swap(0, Ordering::AcqRel)),
            Some(StopCause::Trip)
        );
    }

    #[test]
    fn a_confirmed_stop_keeps_its_token_atomic_with_its_cause() {
        let flag = AtomicU64::new(0);
        let one = StopSignal {
            cause: StopCause::Operator,
            token: 31,
        };
        let two = StopSignal {
            cause: StopCause::Operator,
            token: 32,
        };
        assert!(one.raise_on(&flag));
        assert!(!two.raise_on(&flag));
        assert_eq!(
            StopSignal::from_word(flag.swap(0, Ordering::AcqRel)),
            Some(one)
        );
        assert!(two.raise_on(&flag));
        assert_eq!(
            StopSignal::from_word(flag.swap(0, Ordering::AcqRel)),
            Some(two)
        );
    }

    #[test]
    fn confirmed_stop_stays_owed_on_reconnect_without_fabricating_an_answer() {
        let signal = StopSignal {
            cause: StopCause::Operator,
            token: 91,
        };
        let mut owed = StopOwed::default();
        owed.raise_signal(signal);
        owed.written();
        owed.connected(BoardState::On, &DRIVES_ON);
        assert_eq!(owed.due_signal(), Some(signal));
        owed.observe(BoardState::Off, &DRIVES_OFF);
        assert!(!owed.is_owed());
        assert_eq!(owed.due_signal(), None);
    }

    #[test]
    fn an_outcome_is_ok_only_when_taken_and_refused_only_when_refused() {
        let pick = |ev: IpcEvent| match ev {
            IpcEvent::StopOutcome {
                cause, ok, refused, ..
            } => Some((cause, ok, refused)),
            _ => None,
        };
        assert_eq!(
            pick(answered(StopCause::Connect, true, "")),
            Some(("connect".to_string(), true, false))
        );
        assert_eq!(
            pick(answered(StopCause::Operator, false, "stop: not while off")),
            Some(("operator".to_string(), false, true))
        );
        assert_eq!(
            pick(outcome(StopCause::LinkLoss, StopEnd::Failed, String::new())),
            Some(("link_loss".to_string(), false, false))
        );
    }

    #[test]
    fn an_accepted_host_power_command_supersedes_the_owed_stop() {
        let mut stop = StopOwed::default();
        stop.raise(StopCause::Operator);
        stop.written();
        stop.superseded();
        assert_eq!(stop, StopOwed::default());
    }
}
