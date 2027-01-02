//! Whole-turn relabels in the G474's reads (#1282).
//!
//! Per leg, every read is judged against the leg's last usable read. A step of half a turn or more is a relabel
//! when it is not where the leg was sent: with the drives on, the step is compared with the change of the sent
//! crank angle between the leg's own two read stamps — a step the command explains is motion however the gap came
//! (lost STATUS, the leg's own missing answers), and one it does not is a relabel, a drive that restarted or lost
//! count in its silence included (#1985). When the command over the span is not known, the step is a relabel. With
//! the drives off it is a relabel only past the crank's fastest times the gap. Across a gap, a stamp that went
//! back, or the settle after a leg's first read it is a relabel too. An endless axis is on the wire within one output
//! turn, so where the drives were on at the frame before and the time between two reads lets it have gone half a
//! turn, the count is unknown whatever the step reads, and that is a relabel. The engine trips on a relabel with the drives
//! on (`engine/tick.rs`), and the host doubts the pose on that trip (`host/served/rtrun.py`).

use std::f64::consts::PI;

use crate::AXES;
use crate::fw_cfg::{ENDLESS, F5_RPM, RATIO};

/// One motor turn of axis `i` in crank rad (`host/link/calmodel.py` TURN).
pub const fn turn_rad(i: usize) -> f64 {
    2.0 * PI / RATIO[i]
}

/// The fastest axis `i` turns, rad/s: the F5 speed field's top, `FW_F5_RPM`, through its gearbox.
/// `tests/fixtures/f5_limits.json` pins the Stewart's RPM, and one Rust and one Python test read it.
pub const fn v_max_rad_s(i: usize) -> f64 {
    F5_RPM * 2.0 * PI / 60.0 / RATIO[i]
}
/// G474 stamp seconds a leg stays unsettled after its first read, a gap or a stamp going back (`SETTLE`).
pub const SETTLE_S: f64 = 1.0;

/// The legs one STATUS relabelled: bit `i` of `legs`, and each one's read before the step (`was_rad[i]`, rad).
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Relabel {
    pub legs: u8,
    pub was_rad: [f64; AXES],
    /// The drives were on in this frame or in the one before it.
    pub driven: bool,
}

#[derive(Debug, Clone, Copy)]
struct Leg {
    /// The leg's last usable read: (angle rad, G474 stamp s, the same instant on the host clock, s).
    last: Option<(f64, f64, f64)>,
    /// A read came with the leg's angle unknown since `last`.
    gap: bool,
    /// The stamp the leg's unsettled stretch ends at.
    until: f64,
}

/// Entries of sent-crank history: 512 ticks is 0.64 s at 800 Hz, past the longest silence the board rides
/// through (three missing answers) and short of the 2 s gaps the strict answer exists for.
const SENT_CAP: usize = 512;
/// How stale the sent entry nearest a span end may be for the command over the span to count as known, s:
/// while the engine sends, entries stand a tick apart; an end this far from its nearest entry sat through a
/// stretch with no sends (drives off, a stop, the board holding by itself), so the command is not known.
const COVER_TOL_S: f64 = 0.010;

/// Fixed ring of the cranks as sent, by host-clock time, monotonic. No allocation after `new`.
#[derive(Debug, Clone)]
struct SentHist {
    entries: [(f64, [f64; AXES]); SENT_CAP],
    head: usize,
    len: usize,
}

impl SentHist {
    fn new() -> Self {
        Self {
            entries: [(0.0, [0.0; AXES]); SENT_CAP],
            head: 0,
            len: 0,
        }
    }

    fn push(&mut self, t: f64, q: &[f64; AXES]) {
        if self.len > 0 {
            let newest = (self.head + self.len - 1) % SENT_CAP;
            if self.entries[newest].0 == t {
                self.entries[newest].1 = *q;
                return;
            }
        }
        let idx = (self.head + self.len) % SENT_CAP;
        if self.len == SENT_CAP {
            self.head = (self.head + 1) % SENT_CAP;
        } else {
            self.len += 1;
        }
        self.entries[idx] = (t, *q);
    }

    /// The latest entry at or before `t`.
    fn at_or_before(&self, t: f64) -> Option<(f64, [f64; AXES])> {
        let (mut lo, mut hi) = (0usize, self.len);
        while lo < hi {
            let mid = (lo + hi) / 2;
            if self.entries[(self.head + mid) % SENT_CAP].0 <= t {
                lo = mid + 1;
            } else {
                hi = mid;
            }
        }
        (lo > 0).then(|| self.entries[(self.head + lo - 1) % SENT_CAP])
    }

    /// The sent change of `leg` between host times `t0` and `t1`, when both ends stand within
    /// `COVER_TOL_S` of a sent entry; `None` when the command over the span is not known.
    fn cmd_delta(&self, leg: usize, t0: f64, t1: f64) -> Option<f64> {
        let (ta, qa) = self.at_or_before(t0)?;
        if t0 - ta > COVER_TOL_S {
            return None;
        }
        let (tb, qb) = self.at_or_before(t1)?;
        if t1 - tb > COVER_TOL_S {
            return None;
        }
        Some(qb[leg] - qa[leg])
    }
}

/// The turn judge of one engine, fed every new STATUS frame in arrival order.
#[derive(Debug, Clone)]
pub struct TurnJudge {
    legs: [Leg; AXES],
    prev_on: bool,
    sent: SentHist,
}

impl Default for TurnJudge {
    fn default() -> Self {
        Self::new()
    }
}

impl TurnJudge {
    pub fn new() -> Self {
        Self {
            legs: [Leg {
                last: None,
                gap: false,
                until: f64::NEG_INFINITY,
            }; AXES],
            prev_on: false,
            sent: SentHist::new(),
        }
    }

    /// Records the cranks as sent at host-clock time `t` (s): what later steps are compared against.
    pub fn note_sent(&mut self, t: f64, q: &[f64; AXES]) {
        if t.is_finite() && q.iter().all(|v| v.is_finite()) {
            self.sent.push(t, q);
        }
    }

    /// One STATUS frame: whether the G474 reports the drives on, the per-leg validity bits, the reads (rad), their
    /// G474 stamps (s) and the same instants on the host clock (s). `Some` when at least one leg was relabelled.
    pub fn frame(
        &mut self,
        on: bool,
        qok: u8,
        q: &[f64; AXES],
        t: &[f64; AXES],
        th: &[f64; AXES],
    ) -> Option<Relabel> {
        let was_on = self.prev_on;
        let driven = was_on || on;
        self.prev_on = on;

        let mut legs = 0u8;
        let mut was_rad = [0.0; AXES];
        for (i, leg) in self.legs.iter_mut().enumerate() {
            if (qok >> i) & 1 == 0 || !q[i].is_finite() || !t[i].is_finite() || !th[i].is_finite() {
                leg.gap = leg.last.is_some();
                continue;
            }
            let ti = t[i];
            // A repeated stamp is no going back: the G474's 800 Hz STATUS repeats one (#943).
            let fresh = match leg.last {
                None => true,
                Some((_, t_prev, _)) => leg.gap || ti < t_prev,
            };
            if let Some((q_prev, t_prev, th_prev)) = leg.last {
                let step = q[i] - q_prev;
                let uncounted = ENDLESS && was_on && ti - t_prev > PI / v_max_rad_s(i);
                let relabel = uncounted
                    || step.abs() >= turn_rad(i) / 2.0
                        && (fresh
                            || ti < leg.until
                            || if driven {
                                // The command over the span is known only where sent entries cover both ends.
                                match self.sent.cmd_delta(i, th_prev, th[i]) {
                                    Some(cmd) => (step - cmd).abs() >= turn_rad(i) / 2.0,
                                    None => true,
                                }
                            } else {
                                step.abs() > v_max_rad_s(i) * (ti - t_prev)
                            });
                if relabel {
                    legs |= 1 << i;
                    was_rad[i] = q_prev;
                }
            }
            if fresh {
                leg.until = ti + SETTLE_S;
            }
            leg.last = Some((q[i], ti, th[i]));
            leg.gap = false;
        }
        (legs != 0).then_some(Relabel {
            legs,
            was_rad,
            driven,
        })
    }
}

#[cfg(all(test, machine = "stewart"))]
mod tests {
    use std::path::PathBuf;

    use super::*;

    const TURN_RAD: f64 = turn_rad(0);
    use crate::wire::QOK_ALL;

    /// Feeds STATUS frames whose host stamps equal their G474 stamps.
    struct Feed {
        j: TurnJudge,
    }

    impl Feed {
        fn new() -> Self {
            Self {
                j: TurnJudge::new(),
            }
        }

        fn frame(&mut self, qok: u8, q: [f64; AXES], t: [f64; AXES], on: bool) -> Option<Relabel> {
            self.j.frame(on, qok, &q, &t, &t)
        }

        /// The cranks as sent at `t`, leg 0 at `q0` and the rest at 0.
        fn sent0(&mut self, t: f64, q0: f64) {
            self.j.note_sent(t, &[q0, 0.0, 0.0, 0.0, 0.0, 0.0]);
        }

        /// The next frame with leg 0 reading `q0` at stamp `t` and every other leg reading 0 at the same stamp.
        fn leg0(&mut self, q0: f64, t: f64, on: bool) -> u8 {
            self.leg0_qok(QOK_ALL, q0, t, on)
        }

        fn leg0_qok(&mut self, qok: u8, q0: f64, t: f64, on: bool) -> u8 {
            let mut q = [0.0; AXES];
            q[0] = q0;
            self.frame(qok, q, [t; AXES], on).map_or(0, |r| r.legs)
        }
    }

    #[test]
    fn a_turn_one_status_after_a_gap_is_a_relabel_though_the_crank_could_move_it() {
        let mut f = Feed::new();
        assert_eq!(f.leg0(0.0, 1.0, false), 0);
        assert_eq!(f.leg0_qok(QOK_ALL & !1, 0.0, 1.1, false), 0); // leg 0 unknown
        assert_eq!(f.leg0((-8.09_f64).to_radians(), 4.0, false), 0); // its first angle back
        // 22.5 deg in 47 ms is under V_MAX x dt (52 deg), still a relabel: a fresh leg after a gap is never motion
        assert_eq!(
            f.leg0((-8.09_f64).to_radians() - TURN_RAD, 4.047, false),
            0b1
        );
    }

    #[test]
    fn the_same_step_after_the_settle_is_motion_when_the_crank_could_make_it() {
        let mut f = Feed::new();
        f.leg0(0.0, 1.0, false);
        f.leg0(0.0, 1.0 + SETTLE_S + 0.1, false);
        // 22.5 deg in 47 ms: the crank could make it
        assert_eq!(f.leg0(TURN_RAD, 1.0 + SETTLE_S + 0.147, false), 0);
    }

    #[test]
    fn a_stamp_that_went_back_opens_a_new_settle() {
        let mut f = Feed::new();
        f.leg0(0.0, 50.0, false);
        f.leg0(0.0, 51.0 + SETTLE_S, false);
        assert_eq!(f.leg0(0.0, 3.0, false), 0); // a G474 reset: the stamps restart
        assert_eq!(f.leg0(TURN_RAD, 3.047, false), 0b1);
    }

    #[test]
    fn the_first_read_of_a_session_opens_the_settle_too() {
        let mut f = Feed::new();
        assert_eq!(f.leg0(0.0, 0.0, false), 0);
        assert_eq!(f.leg0(TURN_RAD, 0.047, false), 0b1);
        assert_eq!(f.leg0(TURN_RAD + 0.001, SETTLE_S + 0.5, false), 0);
    }

    #[test]
    fn a_repeated_stamp_is_no_going_back_so_it_does_not_reopen_the_settle() {
        // #943: the G474 repeats one read's stamp across several reads (seven at one stamp on the bench). A repeat
        // judges as its one copy does, at a gap where the crank could make the step, and where it could not.
        for gap in [0.030, 0.200] {
            let mut verdicts = Vec::new();
            for copies in [1, 7] {
                let mut f = Feed::new();
                f.leg0(0.0, 1.0, false); // the first read opens the settle to 2.0
                for _ in 0..copies {
                    f.leg0(0.0, 2.1, false); // settled, and its stamp repeated
                }
                verdicts.push(f.leg0(TURN_RAD, 2.1 + gap, false));
            }
            assert_eq!(verdicts, [0, 0], "gap {gap}");
        }
    }

    #[test]
    fn a_step_the_command_explains_is_motion_and_one_it_does_not_is_a_relabel() {
        // #1985: the step between a leg's two reads is compared with the sent change over the same span:
        // explained (a fast move carried across missing answers) is motion at any gap; unexplained by a
        // whole turn is a relabel; a step under half a turn is none, however far the command moved.
        // (span s, sent change deg, read step deg, verdict)
        let cases: [(f64, f64, f64, u8); 5] = [
            (0.040, 0.0, 11.25, 0b1),
            (0.160, 11.25, 11.25, 0),
            (0.160, 22.5, 45.0, 0b1),
            (0.160, -11.25, 11.25, 0b1),
            (0.160, 30.0, 5.0, 0),
        ];
        for (span_s, cmd_deg, step_deg, want) in cases {
            let mut f = Feed::new();
            let t0 = 1.0 + SETTLE_S + 0.1;
            f.leg0(0.0, 1.0, true);
            f.leg0(0.0, t0, true);
            f.sent0(t0, 0.0);
            f.sent0(t0 + span_s, cmd_deg.to_radians());
            assert_eq!(
                f.leg0(step_deg.to_radians(), t0 + span_s, true),
                want,
                "span {span_s} s, sent {cmd_deg} deg, step {step_deg} deg"
            );
        }
    }

    #[test]
    fn a_step_with_no_known_command_is_a_relabel() {
        // No sent entry covers the span (the daemon just started, a stop inside it): the strict answer.
        let mut f = Feed::new();
        f.leg0(0.0, 1.0, true);
        f.leg0(0.0, 1.0 + SETTLE_S + 0.1, true);
        assert_eq!(f.leg0(TURN_RAD, 1.0 + SETTLE_S + 0.1 + 0.160, true), 0b1);
    }

    #[test]
    fn a_turn_off_at_the_first_read_back_after_a_long_gap_is_a_relabel() {
        let mut f = Feed::new();
        f.leg0(0.0, 1.0, true);
        f.leg0(0.0, 1.0 + SETTLE_S + 0.1, true);
        assert_eq!(f.leg0_qok(QOK_ALL & !1, 0.0, 2.2, true), 0); // leg 0 unknown for 2 s
        assert_eq!(f.leg0(TURN_RAD, 4.2, true), 0b1);
        // The same first read back with the command over the gap known and explaining the step: still a
        // relabel, because the first read after a gap is unsettled (`fresh`).
        let mut f = Feed::new();
        f.leg0(0.0, 1.0, true);
        f.leg0(0.0, 1.0 + SETTLE_S + 0.1, true);
        f.sent0(1.0 + SETTLE_S + 0.1, 0.0);
        f.sent0(4.2, TURN_RAD);
        assert_eq!(f.leg0_qok(QOK_ALL & !1, 0.0, 2.2, true), 0);
        assert_eq!(f.leg0(TURN_RAD, 4.2, true), 0b1);
    }

    #[test]
    fn the_drives_of_the_previous_frame_count_as_driven() {
        // "On" in either the previous STATUS or this one. Off after on, the step is still under drive.
        let mut f = Feed::new();
        f.leg0(0.0, 1.0, true);
        f.leg0(0.0, 2.1, true);
        let r = f.frame(
            QOK_ALL,
            [TURN_RAD / 2.0, 0.0, 0.0, 0.0, 0.0, 0.0],
            [2.14; AXES],
            false,
        );
        assert_eq!(r.map(|r| (r.legs, r.driven)), Some((0b1, true)));
    }

    #[test]
    fn a_step_past_the_sent_history_is_a_relabel_at_any_span() {
        // The sent entries stand at the first read's instant only: the span's far end is uncovered, so the
        // command is not known and the answer is strict, at a short span and a long one alike.
        for span_s in [0.040, 2.0] {
            let mut f = Feed::new();
            let t0 = 1.0 + SETTLE_S + 0.1;
            f.leg0(0.0, 1.0, true);
            f.leg0(0.0, t0, true);
            f.sent0(t0, 0.0);
            assert_eq!(
                f.leg0(TURN_RAD / 2.0, t0 + span_s, true),
                0b1,
                "span {span_s} s"
            );
        }
    }

    /// `V_MAX_RAD_S` is the F5 field's top through the gearbox, with the ceiling read from the fixture the host's
    /// `F5_RPM_MAX` is pinned to (`tests/test_f5_limits.py`): a drift on either side fails a test.
    #[test]
    #[allow(clippy::unwrap_used, clippy::expect_used)]
    fn v_max_is_the_shared_f5_ceiling_through_the_gearbox() {
        let path = PathBuf::from(env!("CARGO_MANIFEST_DIR"))
            .join("../../../tests/fixtures/f5_limits.json");
        let fixture: serde_json::Value =
            serde_json::from_str(&std::fs::read_to_string(path).unwrap()).unwrap();
        let rpm = fixture["f5_rpm_max"].as_f64().unwrap();
        assert!((v_max_rad_s(0) - rpm * std::f64::consts::TAU / 60.0 / RATIO[0]).abs() < 1e-12);
    }
}
