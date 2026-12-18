//! The stop the daemon still owes the board (#1425).
//!
//! A stop raised while the link is down, and the brake written on a link loss, reach the board only if the daemon sends
//! them again on a later connection. `StopOwed` keeps a stop owed until a fresh STATUS shows the board has taken it, or
//! until the board accepts a host power command sent after it. The stop is due once per connection. A reconnect never
//! clears it.

use sp2_core::LEGS;
use sp2_core::wire::{BoardState, DriveState};

/// A stop the board has not been seen to take, and whether the current connection still has to write it.
#[derive(Debug, Default, Clone, Copy, PartialEq, Eq)]
pub struct StopOwed {
    owed: bool,
    due: bool,
}

impl StopOwed {
    /// A stop was raised: an operator's Stop, or the brake written on a link loss.
    pub fn raise(&mut self) {
        self.owed = true;
        self.due = true;
    }

    /// The link is up again. A board that has already stopped releases the stop; otherwise it is due on this connection.
    pub fn connected(&mut self, board: BoardState, drives: &[DriveState; LEGS]) {
        if self.owed && took(board, drives) {
            self.owed = false;
        }
        self.due = self.owed;
    }

    /// A fresh STATUS. A board that has stopped releases the stop.
    pub fn observe(&mut self, board: BoardState, drives: &[DriveState; LEGS]) {
        if self.owed && took(board, drives) {
            self.owed = false;
            self.due = false;
        }
    }

    /// The board accepted a host power command other than Stop after the stop: the host has taken the board back.
    pub fn superseded(&mut self) {
        self.owed = false;
        self.due = false;
    }

    /// The stop was written on this connection.
    pub fn written(&mut self) {
        self.due = false;
    }

    /// Whether this connection has to write the stop now.
    pub fn is_due(&self) -> bool {
        self.due
    }

    /// Whether a stop is still owed.
    pub fn is_owed(&self) -> bool {
        self.owed
    }
}

/// A board has taken a stop once it is Stopped or Off, or once it is not driving: not On or Enabling, with no drive On.
/// Stopped is the braked, holding state a Stop asks for, and its drives stay On while they hold (fw_power.c, `power_stop`).
/// A fault still settling into Stopped has a drive On: it has not taken the stop yet (`fw_stop_settle`).
fn took(board: BoardState, drives: &[DriveState; LEGS]) -> bool {
    if matches!(board, BoardState::Stopped | BoardState::Off) {
        return true;
    }
    !matches!(board, BoardState::On | BoardState::Enabling) && !drives.contains(&DriveState::On)
}

#[cfg(test)]
mod tests {
    use super::*;

    const DRIVES_OFF: [DriveState; LEGS] = [DriveState::Off; LEGS];
    const DRIVES_ON: [DriveState; LEGS] = [DriveState::On; LEGS];

    #[test]
    fn a_raised_stop_is_due_until_written_and_stays_owed_until_the_board_takes_it() {
        let mut stop = StopOwed::default();
        stop.raise();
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
        stop.raise();
        stop.written();
        stop.connected(BoardState::Fault, &DRIVES_ON);
        assert!(stop.is_due() && stop.is_owed());
    }

    #[test]
    fn a_board_that_already_stopped_releases_the_stop_on_reconnect() {
        let mut stop = StopOwed::default();
        stop.raise();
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
    fn an_accepted_host_power_command_supersedes_the_owed_stop() {
        let mut stop = StopOwed::default();
        stop.raise();
        stop.written();
        stop.superseded();
        assert_eq!(stop, StopOwed::default());
    }
}
