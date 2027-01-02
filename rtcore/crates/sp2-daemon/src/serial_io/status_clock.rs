use sp2_core::clock::ClockModel;
use sp2_core::engine::Abandon;
use sp2_core::fw_cfg::RISE;
use sp2_core::wire::{Decoder, StatusMsg, WireMsg};

use crate::link_stats::LinkStats;

// The G474's FW_READ_FRESH, below its FW_USB_QUIET. Keep the parity test below.
pub(super) const MOTION_READ_MAX_AGE_S: f64 = 0.1;
/// The link reader's silence cut, in seconds: a silence this long is held
/// (its picture asked for) and reported by `link_watch`. The host's count of
/// link silences starts at 250 ms, so 40 ms keeps one source for both cuts (the
/// Python-era `STALL_S`).
pub(crate) const LINK_STALL_S: f64 = 0.040;

fn sample_status_clock(clock: &mut ClockModel, received: f64, stamp: f64) {
    if stamp < clock.now {
        *clock = ClockModel::new(RISE, f64::INFINITY);
    }
    clock.sample(received, stamp, None);
}

/// Starts a connection's status clock: re-anchored, as a fresh daemon starts it. The uplink minimum (`up`) only lowers as faster frames
/// arrive, so a baseline set on delayed first frames is corrected downward, and a later, more delayed frame still reads stale. A link clock
/// stepped between connections (a reopen, #1485) would otherwise leave `up` at the old offset: every status stale until the leak caught up.
/// Returns false when `link_now` is NaN (the emulator's clock file unreadable): the model is left empty until a readable frame anchors it,
/// and Enable and TARGET wait for that anchor.
pub(super) fn begin_status_clock(clock: &mut ClockModel, link_now: f64, first_stamp: f64) -> bool {
    *clock = ClockModel::new(RISE, f64::INFINITY);
    sample_status_clock(clock, link_now, first_stamp);
    link_now.is_finite() && first_stamp.is_finite()
}

/// Anchors at the frame's own receipt when the connection has no anchor yet, so a board rebooted or a link clock stepped during an
/// outage is re-anchored (#1485); otherwise samples.
pub(super) fn anchor_or_sample(
    clock: &mut ClockModel,
    anchored: &mut bool,
    rx_now: f64,
    stamp: f64,
) {
    if *anchored {
        sample_status_clock(clock, rx_now, stamp);
    } else {
        *anchored = begin_status_clock(clock, rx_now, stamp);
    }
}

fn status_is_stale(clock: &ClockModel, now: f64) -> bool {
    let age = now - (clock.now + clock.up);
    !age.is_finite() || age >= MOTION_READ_MAX_AGE_S
}

/// Why the last STATUS cannot be acted on (`act`: drive, enable) at link time `now`, None when it is fresh enough. A link time that could not
/// be read (NaN: the emulator's clock file, #1309) is stale as any old STATUS is, and the stop stays (#1485), but the reason names the clock:
/// the board was talking and its STATUS was fresh, only the clock it is judged on was unreadable (#1537). The wording is the engine's own for
/// the same failure (sp2-core `Abandon::LinkClockUnreadable`).
pub(super) fn stale_why(clock: &ClockModel, now: f64, act: &str) -> Option<String> {
    if !now.is_finite() {
        return Some(format!(
            "{}: no STATUS can be judged fresh enough to {act}",
            Abandon::LinkClockUnreadable
        ));
    }
    status_is_stale(clock, now).then(|| format!("STATUS too old to {act}"))
}

/// A stale status goes to the host with no valid leg (qok 0) instead of being dropped: an Enable on those legs is refused
/// as having no valid position after a reset (host/machine/machine.py), and `rt-tick` does not count it as an on machine
/// (`qok == QOK_ALL`, sp2-core engine/tick.rs). A fresh status is unchanged.
pub(super) fn published_status(mut s: StatusMsg, stale: bool) -> StatusMsg {
    if stale {
        s.qok = 0;
    }
    s
}

/// Decodes one read and counts its STATUS frames and rejects at once, before any of them is handled (#1325): a frame that ends the link
/// mid-read (a stale STATUS while driving) returns from the read's loop, and the connection's decoder goes with it, so a count taken after
/// the loop missed that read. `counted`: the decoder's (statuses, bad) already counted.
pub(super) fn feed_counted(
    dec: &mut Decoder,
    bytes: &[u8],
    stats: &LinkStats,
    counted: &mut (u64, u64),
) -> Vec<WireMsg> {
    let msgs = dec.feed(bytes);
    stats.statuses(dec.statuses - counted.0);
    stats.bad(dec.bad - counted.1);
    *counted = (dec.statuses, dec.bad);
    msgs
}

#[cfg(test)]
#[allow(clippy::unwrap_used, clippy::expect_used)]
mod tests {
    use sp2_core::AXES;
    use sp2_core::engine::ControlEngine;
    use sp2_core::wire::{BoardState, DriveState, QOK_ALL, Status};

    use super::*;
    #[cfg(machine = "stewart")]
    use crate::machine::symmetric_ik;

    /// The number firmware/g474/core/fw_cfg.h gives `name`, read from the header's text.
    fn define(name: &str) -> Option<f64> {
        let header = include_str!("../../../../../firmware/g474/core/fw_cfg.h");
        let prefix = format!("#define {name} ");
        header
            .lines()
            .find_map(|line| line.strip_prefix(prefix.as_str()))
            .and_then(|line| line.split_whitespace().next())
            .and_then(|value| value.parse::<f64>().ok())
    }

    #[test]
    fn motion_budget_matches_firmware() {
        assert_eq!(define("FW_READ_FRESH"), Some(MOTION_READ_MAX_AGE_S));
        assert_eq!(
            define("FW_USB_QUIET"),
            Some(sp2_core::engine::FW_USB_QUIET_S)
        );
    }

    /// #1727: the engine's link clock and the status clock drift and restart by the header's numbers, the ones the board's playout and the
    /// host's clock fit (hwc/motor/fwcfg.py) take: a typed copy fails here once the header changes.
    #[test]
    fn the_link_clocks_take_the_firmwares_rise_and_rebase() {
        #[cfg(machine = "stewart")]
        let engine = ControlEngine::new(symmetric_ik(), None, 800.0, 1);
        #[cfg(machine = "gimbal")]
        let engine = ControlEngine::new(sp2_core::machine::Kinematics, None, 800.0, 1);
        let mut begun = ClockModel::new(f64::NAN, f64::NAN);
        begin_status_clock(&mut begun, 0.0, 10.0);
        let mut restarted = ClockModel::new(f64::NAN, f64::NAN);
        restarted.now = 10.0;
        sample_status_clock(&mut restarted, 0.1, 9.0); // the board's clock went backwards
        let rise = define("FW_RISE");
        assert_eq!(
            [
                Some(engine.clock.rise),
                Some(engine.clock.rebase),
                Some(begun.rise),
                Some(restarted.rise)
            ],
            [rise, define("FW_PLAY_REBASE"), rise, rise],
            "engine rise, engine rebase, status clock begun, status clock restarted"
        );
    }

    #[test]
    fn age_includes_both_backlog_and_time_since_read() {
        let mut clock = ClockModel::new(RISE, f64::INFINITY);
        sample_status_clock(&mut clock, 0.0, 10.0);
        sample_status_clock(&mut clock, 0.09, 10.02);
        assert!(!status_is_stale(&clock, 0.09));
        assert!(status_is_stale(&clock, 0.13));
        // No clock reading (the link clock unreadable, #1309) is a stale status: its age is not finite.
        assert!(status_is_stale(&clock, f64::NAN));
        sample_status_clock(&mut clock, 13.0, 10.03);
        assert!(status_is_stale(&clock, 13.0));
    }

    /// A STATUS late by more than the engine's rebase (a host that slept, a burst after a stall) is a late one, not a new clock: stale
    /// however late, on the clock a connection begins and on the one a board restart begins.
    #[test]
    fn a_status_is_stale_however_late_on_the_clocks_the_daemon_begins() {
        for late in [0.15, 1.5, 13.0] {
            let mut begun = ClockModel::new(f64::NAN, f64::NAN);
            begin_status_clock(&mut begun, 0.0, 10.0);
            let mut restarted = begun;
            sample_status_clock(&mut restarted, 0.1, 9.0); // the board's clock went backwards
            for (name, clock, stamp, prompt) in [
                ("begun", &mut begun, 10.01, 0.01),
                ("restarted", &mut restarted, 9.01, 0.11),
            ] {
                sample_status_clock(clock, prompt + late, stamp);
                assert!(
                    status_is_stale(clock, prompt + late),
                    "{name}: a STATUS {late} s late reads fresh"
                );
            }
        }
    }

    /// A reconnect re-anchors the status clock: a link step of +0.2 s between connections leaves the new connection's statuses fresh, and a
    /// frame 0.15 s more delayed than the prompt ones is still stale (the re-anchor must not make a delayed frame look fresh).
    #[test]
    fn a_reconnect_re_anchors_the_status_clock_and_a_delayed_frame_stays_stale() {
        let mut clock = ClockModel::new(RISE, f64::INFINITY);
        // Connection 1: link time = board time - 10.0, prompt frames.
        begin_status_clock(&mut clock, 0.0, 10.0);
        for k in 1..20 {
            let stamp = 10.0 + k as f64 * 0.01;
            sample_status_clock(&mut clock, stamp - 10.0, stamp);
        }
        // Connection 2: the link clock stepped +0.2 s (link time = board time - 9.8).
        let stamp0 = 10.5;
        begin_status_clock(&mut clock, stamp0 - 9.8, stamp0);
        for k in 1..6 {
            let stamp = stamp0 + k as f64 * 0.01;
            sample_status_clock(&mut clock, stamp - 9.8, stamp);
            assert!(
                !status_is_stale(&clock, stamp - 9.8),
                "frame {k} after the reconnect is stale"
            );
        }
        // One frame 0.15 s later than its stamp says: stale.
        let stamp = stamp0 + 0.1;
        sample_status_clock(&mut clock, stamp - 9.8 + 0.15, stamp);
        assert!(status_is_stale(&clock, stamp - 9.8 + 0.15));
    }

    /// A connect on an unreadable link clock is unanchored and judges nothing fresh on the previous connection's model.
    #[test]
    fn a_reconnect_on_an_unreadable_link_clock_is_unanchored_and_judges_nothing_fresh() {
        let mut clock = ClockModel::new(RISE, f64::INFINITY);
        assert!(begin_status_clock(&mut clock, 0.0, 10.0));
        for k in 1..20 {
            let stamp = 10.0 + k as f64 * 0.01;
            sample_status_clock(&mut clock, stamp - 10.0, stamp);
        }
        assert!(!begin_status_clock(&mut clock, f64::NAN, 10.21));
        assert!(stale_why(&clock, 0.22, "enable").is_some());
    }

    /// After an unanchored connect, the first readable frame anchors: a board rebooted during the outage, with stamps past the old ones
    /// (so `sample_status_clock`'s reset does not fire) and another link offset, reads fresh from there, and a frame 0.15 s late reads stale.
    #[test]
    fn the_first_readable_frame_after_an_unanchored_connect_anchors_the_status_clock() {
        let mut clock = ClockModel::new(RISE, f64::INFINITY);
        let mut anchored = begin_status_clock(&mut clock, 0.0, 10.0);
        for k in 1..20 {
            let stamp = 10.0 + k as f64 * 0.01;
            anchor_or_sample(&mut clock, &mut anchored, stamp - 10.0, stamp);
        }
        anchored = begin_status_clock(&mut clock, f64::NAN, 12.0);
        assert!(!anchored);
        // The rebooted board: stamp 12.0 at link time 62.0, link = board + 50 (it was board - 10 before the outage).
        anchor_or_sample(&mut clock, &mut anchored, 62.0, 12.0);
        assert!(anchored);
        for k in 1..6 {
            let stamp = 12.0 + k as f64 * 0.01;
            anchor_or_sample(&mut clock, &mut anchored, stamp + 50.0, stamp);
            assert_eq!(stale_why(&clock, stamp + 50.0, "enable"), None, "frame {k}");
        }
        let stamp = 12.1;
        anchor_or_sample(&mut clock, &mut anchored, stamp + 50.0 + 0.15, stamp);
        assert!(stale_why(&clock, stamp + 50.0 + 0.15, "enable").is_some());
    }

    /// #1537: a STATUS judged at an unreadable link time is stale, and the reason names the clock; an old one is named as old.
    #[test]
    fn a_stale_reason_names_an_unreadable_clock_and_an_old_status_apart() {
        let mut clock = ClockModel::new(RISE, f64::INFINITY);
        sample_status_clock(&mut clock, 0.0, 10.0);
        assert_eq!(stale_why(&clock, 0.01, "drive"), None);
        assert_eq!(
            stale_why(&clock, 0.13, "drive").as_deref(),
            Some("STATUS too old to drive")
        );
        let why = stale_why(&clock, f64::NAN, "enable").unwrap_or_default();
        assert!(
            why.starts_with("the link clock could not be read") && why.ends_with("to enable"),
            "{why}"
        );
    }

    fn status_msg(qok: u8) -> StatusMsg {
        StatusMsg {
            seq: 1,
            status: Status {
                t: [0.0; AXES],
                q: [0.0; AXES],
                state: BoardState::Off,
                drives: [DriveState::Off; AXES],
                fault: None,
                clearable: false,
                now: 0.0,
                off: 0.0,
                back_mask: None,
            },
            fw: 0,
            cfg: 0,
            tgt: 0,
            ack: 0,
            qok,
        }
    }

    #[test]
    fn a_stale_status_is_published_with_no_valid_leg_and_a_fresh_one_is_unchanged() {
        assert_eq!(published_status(status_msg(QOK_ALL), true).qok, 0);
        assert_eq!(published_status(status_msg(QOK_ALL), false).qok, QOK_ALL);
    }
}
