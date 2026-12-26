//! Whole-turn relabels in the G474's reads (#1282).
//!
//! Per leg, every read is judged against the leg's last usable read and the G474's own stamps. A step of half a turn
//! or more is a relabel when the crank could not have made it: with the drives on and no STATUS lost, at any gap up
//! to the board's stall gap (`STALL_READ_S`); beyond it, only when it exceeds the crank's fastest times the gap
//! between the leg's own two reads. A longer gap is that leg's own missing answers, whose stamps span the crank's
//! motion (#1985). Across a gap, a stamp that went back, or the settle after a leg's first read it is a relabel too.
//! The engine trips on a relabel with the drives on (`engine/tick.rs`), and the host doubts the pose on that trip
//! (`host/served/rtrun.py`).

use std::f64::consts::PI;

use crate::LEGS;
use crate::wire::GEAR_RATIO;

/// One motor turn in crank rad (`host/link/calmodel.py` TURN).
pub const TURN_RAD: f64 = 2.0 * PI / GEAR_RATIO;
/// The crank's fastest, rad/s: the F5 speed field's top, `F5_RPM_MAX` (3000 RPM, `hw/servo.py`), through the gearbox.
/// `tests/fixtures/f5_limits.json` pins that RPM, and one Rust and one Python test read it.
pub const V_MAX_RAD_S: f64 = 3000.0 * 2.0 * PI / 60.0 / GEAR_RATIO;
/// The board's stall gap, s (`FW_STALL_READ`, `firmware/g474/core/fw_cfg.h`, generated into `fw_cfg`): the board
/// counts a position-read gap past it while ON as a stall, so a driven leg read within it was read on time.
pub const STALL_READ_S: f64 = crate::fw_cfg::STALL_READ;
/// G474 stamp seconds a leg stays unsettled after its first read, a gap or a stamp going back (`SETTLE`).
pub const SETTLE_S: f64 = 1.0;

/// The legs one STATUS relabelled: bit `i` of `legs`, and each one's read before the step (`was_rad[i]`, rad).
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Relabel {
    pub legs: u8,
    pub was_rad: [f64; LEGS],
    /// The drives were on in this frame or in the one before it.
    pub driven: bool,
}

#[derive(Debug, Clone, Copy)]
struct Leg {
    /// The leg's last usable read: (angle rad, G474 stamp s).
    last: Option<(f64, f64)>,
    /// A read came with the leg's angle unknown since `last`.
    gap: bool,
    /// The stamp the leg's unsettled stretch ends at.
    until: f64,
}

/// The turn judge of one engine, fed every new STATUS frame in arrival order.
#[derive(Debug, Clone)]
pub struct TurnJudge {
    legs: [Leg; LEGS],
    prev_seq: Option<u16>,
    prev_on: bool,
    prev_arr_t: f64,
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
            }; LEGS],
            prev_seq: None,
            prev_on: false,
            prev_arr_t: f64::NAN,
        }
    }

    /// One STATUS frame: its sequence number, whether the G474 reports the drives on, the per-leg validity bits, the
    /// reads (rad) and their G474 stamps (s). `Some` when at least one leg was relabelled.
    pub fn frame(
        &mut self,
        seq: u16,
        on: bool,
        qok: u8,
        q: &[f64; LEGS],
        t: &[f64; LEGS],
    ) -> Option<Relabel> {
        // Frames went missing between this one and the last: the step may span reads the engine never saw.
        let lost = self
            .prev_seq
            .is_some_and(|prev| seq.wrapping_sub(prev).wrapping_sub(1) != 0);
        let driven = self.prev_on || on;
        self.prev_seq = Some(seq);
        self.prev_on = on;
        let arr_dt = t[0] - self.prev_arr_t;
        self.prev_arr_t = t[0];

        let mut legs = 0u8;
        let mut was_rad = [0.0; LEGS];
        for (i, leg) in self.legs.iter_mut().enumerate() {
            if (qok >> i) & 1 == 0 || !q[i].is_finite() || !t[i].is_finite() {
                leg.gap = leg.last.is_some();
                continue;
            }
            let ti = t[i];
            // A repeated stamp is no going back: the G474's 800 Hz STATUS repeats one (#943).
            let fresh = match leg.last {
                None => true,
                Some((_, t_prev)) => leg.gap || ti < t_prev,
            };
            if let Some((q_prev, t_prev)) = leg.last {
                let step = (q[i] - q_prev).abs();
                let dt = ti - t_prev;
                if step >= TURN_RAD / 2.0
                    && ((driven && !lost && arr_dt <= STALL_READ_S)
                        || fresh
                        || ti < leg.until
                        || step > V_MAX_RAD_S * dt)
                {
                    legs |= 1 << i;
                    was_rad[i] = q_prev;
                }
            }
            if fresh {
                leg.until = ti + SETTLE_S;
            }
            leg.last = Some((q[i], ti));
            leg.gap = false;
        }
        (legs != 0).then_some(Relabel {
            legs,
            was_rad,
            driven,
        })
    }
}

#[cfg(test)]
mod tests {
    use std::path::PathBuf;

    use super::*;
    use crate::wire::QOK_ALL;

    /// Feeds STATUS frames with consecutive sequence numbers unless told the frames were lost.
    struct Feed {
        j: TurnJudge,
        seq: u16,
    }

    impl Feed {
        fn new() -> Self {
            Self {
                j: TurnJudge::new(),
                seq: 0,
            }
        }

        fn frame(&mut self, qok: u8, q: [f64; LEGS], t: [f64; LEGS], on: bool) -> Option<Relabel> {
            self.seq = self.seq.wrapping_add(1);
            self.j.frame(self.seq, on, qok, &q, &t)
        }

        /// The next frame with leg 0 reading `q0` at stamp `t` and every other leg reading 0 at the same stamp.
        fn leg0(&mut self, q0: f64, t: f64, on: bool) -> u8 {
            self.leg0_qok(QOK_ALL, q0, t, on)
        }

        fn leg0_qok(&mut self, qok: u8, q0: f64, t: f64, on: bool) -> u8 {
            let mut q = [0.0; LEGS];
            q[0] = q0;
            self.frame(qok, q, [t; LEGS], on).map_or(0, |r| r.legs)
        }

        /// STATUS frames the engine never saw: the next frame's sequence number skips them.
        fn lost(&mut self, n: u16) {
            self.seq = self.seq.wrapping_add(n);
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
    fn a_driven_half_turn_inside_the_stall_gap_is_a_relabel_and_just_beyond_it_motion() {
        // #1985: healthy driven legs are read within the board's stall gap (`FW_STALL_READ`), so a half-turn
        // step just inside it is a relabel at once; just beyond it the leg's own answers were missing, and the
        // crank's fastest could make the step in the gap.
        for (gap_s, want) in [(STALL_READ_S - 0.001, 0b1), (STALL_READ_S + 0.001, 0)] {
            let mut f = Feed::new();
            f.leg0(0.0, 1.0, true);
            f.leg0(0.0, 1.0 + SETTLE_S + 0.1, true);
            assert_eq!(
                f.leg0(TURN_RAD / 2.0, 1.0 + SETTLE_S + 0.1 + gap_s, true),
                want,
                "gap {gap_s} s"
            );
        }
    }

    #[test]
    fn beyond_the_stall_gap_a_step_is_a_relabel_only_past_the_fastest_times_the_gap() {
        // #1985: past the stall gap the leg's answers were missing (one missing for 150 ms in a fast move
        // stands 80 deg/s x 160 ms from its last read); only a step past what the fastest makes in the whole
        // gap is told, at the read that returns.
        let cases: [(f64, f64, u8); 4] = [
            (22.5, 0.160, 0),
            (12.8, 0.160, 0),
            (200.0, 0.160, 0b1),
            (22.5, 2.0, 0),
        ];
        for (step_deg, gap_s, want) in cases {
            let mut f = Feed::new();
            f.leg0(0.0, 1.0, true);
            f.leg0(0.0, 1.0 + SETTLE_S + 0.1, true);
            assert_eq!(
                f.leg0(step_deg.to_radians(), 1.0 + SETTLE_S + 0.1 + gap_s, true),
                want,
                "step {step_deg} deg in {gap_s} s"
            );
        }
    }

    #[test]
    fn lost_status_excuses_only_what_the_crank_could_have_moved() {
        let mut f = Feed::new();
        f.leg0(0.0, 1.0, false);
        f.leg0(0.0, 1.0 + SETTLE_S + 0.1, true);
        f.lost(1);
        // 22.5 deg in 1 ms: no crank does that
        assert_eq!(f.leg0(TURN_RAD, 1.0 + SETTLE_S + 0.101, true), 0b1);
    }

    #[test]
    fn the_drives_of_the_previous_frame_count_as_driven() {
        // linkcore.py: "on" in either the previous STATUS or this one. Off after on, a step the crank could
        // not make in its gap is still a relabel under drive.
        let mut f = Feed::new();
        f.leg0(0.0, 1.0, true);
        f.leg0(0.0, 2.1, true);
        let r = f.frame(
            QOK_ALL,
            [TURN_RAD / 2.0, 0.0, 0.0, 0.0, 0.0, 0.0],
            [2.101; LEGS],
            false,
        );
        assert_eq!(r.map(|r| (r.legs, r.driven)), Some((0b1, true)));
    }

    #[test]
    fn a_step_too_fast_for_its_gap_is_a_relabel_across_a_sequence_wrap_and_a_skip() {
        for skip in [0u16, 1] {
            let mut f = Feed {
                j: TurnJudge::new(),
                seq: 0xFFFF,
            };
            f.leg0(0.0, 1.0, true); // seq 0x0000
            f.leg0(0.0, 1.0 + SETTLE_S + 0.1, true); // seq 0x0001
            f.lost(skip);
            assert_eq!(
                f.leg0(TURN_RAD / 2.0, 1.0 + SETTLE_S + 0.101, true),
                0b1,
                "skip {skip}"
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
        assert!((V_MAX_RAD_S - rpm * std::f64::consts::TAU / 60.0 / GEAR_RATIO).abs() < 1e-12);
    }
}
