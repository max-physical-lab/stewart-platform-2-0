//! Encapsulated trim state (zero-error calibration + backlash ramp + Stop freeze).
//! Keeps trim invariants in one owner so a Stop freeze never leaks across sessions (#145, #563).

use crate::LEGS;
use crate::kin::{CrankIK, DEFAULT_FK_ITERS, DEFAULT_FK_TOL, LashIK};
use crate::safety::{ramp, settle};
use crate::tag_grid::FILTER_DT_MAX_S;

#[derive(Debug, Clone, Copy)]
pub struct TrimState {
    rate_hz: f64,
    pub cal: Option<[f64; LEGS]>,
    pub cur: Option<[f64; LEGS]>,
    pub vel: Option<[f64; LEGS]>,
    pub last_t: Option<f64>,
    pub frozen: bool,
    pub target: Option<[f64; LEGS]>,
    last_lash: Option<[f64; LEGS]>,
    pub dropped: u64,
}

impl TrimState {
    pub fn new(rate_hz: f64) -> Self {
        let rate_hz = if rate_hz.is_finite() && rate_hz > 0.0 {
            rate_hz
        } else {
            crate::HOST_HZ
        };
        Self {
            rate_hz,
            cal: None,
            cur: None,
            vel: None,
            last_t: None,
            frozen: false,
            target: None,
            last_lash: None,
            dropped: 0,
        }
    }

    /// Advances the trim one tick and returns the step taken whole this tick (the effective
    /// `cur` change, zero on a ramp or settle tick): a step of the zero is not motion, so the
    /// caller takes it out where a rate is formed (#2048).
    pub fn update(
        &mut self,
        t: f64,
        is_on: bool,
        lost_pose: bool,
        setpoint: &[f64; LEGS],
        lash: Option<&LashIK>,
    ) -> [f64; LEGS] {
        let dt = if !t.is_finite() {
            0.0
        } else {
            match self.last_t {
                None => 1.0 / self.rate_hz,
                Some(prev) => {
                    let raw = t - prev;
                    if raw.is_finite() {
                        raw.clamp(0.0, FILTER_DT_MAX_S)
                    } else {
                        0.0
                    }
                }
            }
        };
        if t.is_finite() {
            self.last_t = Some(t);
        }
        let lash_off = match lash {
            None => {
                self.last_lash = None;
                None
            }
            Some(l) => match l.offset(setpoint, None) {
                Ok(off) => {
                    self.last_lash = Some(off);
                    Some(off)
                }
                Err(_) => self.last_lash,
            },
        };
        let want = match (self.cal, lash_off) {
            (None, None) => None,
            (Some(c), None) => Some(c),
            (None, Some(l)) => Some(l),
            (Some(c), Some(l)) => Some(core::array::from_fn(|i| c[i] + l[i])),
        };
        self.target = want;
        if self.frozen && is_on {
            let (nt, nv) = settle(self.cur, dt, self.vel);
            self.cur = nt;
            self.vel = nv;
            return [0.0; LEGS];
        }
        if self.cur.is_none() && want.is_none() {
            self.vel = None;
            return [0.0; LEGS];
        }
        if !is_on || lost_pose {
            let before = self.cur.unwrap_or([0.0; LEGS]);
            let after = want.unwrap_or([0.0; LEGS]);
            self.cur = want;
            self.vel = None;
            return core::array::from_fn(|i| after[i] - before[i]);
        }
        let (nt, nv) = ramp(self.cur, want, dt, self.vel);
        self.cur = nt;
        self.vel = nv;
        [0.0; LEGS]
    }

    /// Freeze the trim where it is (a Stop's freeze, or a drop's: `apply`): it settles to rest under
    /// `update` and stays until a motion command `apply_cmd` accepts thaws it (`StartTrajectory`,
    /// `SetPoseTarget`).
    /// Idempotent: freezing a frozen trim changes nothing.
    pub fn freeze(&mut self) {
        self.frozen = true;
    }

    /// What the plate's real crank angle is past the encoder's read: the trim the machine is ramping to (`target`), not the one it has reached
    /// (`cur`). `cur` is the command's offset, moved at most `RAMP` a second so the sent angles do not jump; the motor follows the command,
    /// so while it ramps the plate really moves and `read + cur` stays on the commanded pose. The plate's rotation as the gyro sees it
    /// follows the real angle (`GyroAlarm`).
    pub fn frame(&self) -> [f64; LEGS] {
        self.target.unwrap_or([0.0; LEGS])
    }

    /// Apply `-cur` to commanded crank angles and verify FK closure on `sent + target`: where it
    /// has no pose the trim is dropped, that is frozen at none until a motion command ramps it in
    /// again. A trajectory that starts there drops it on its first tick and runs on without it.
    /// The zeros it comes from (`cal`) stay: the host tells them once.
    /// Returns `(sent_q, dropped_now)`.
    pub fn apply(
        &mut self,
        ik: &CrankIK,
        q: [f64; LEGS],
        setpoint: &[f64; LEGS],
        is_on: bool,
        lost_pose: bool,
    ) -> ([f64; LEGS], bool) {
        let Some(trim) = self.cur else {
            return (q, false);
        };
        let sent: [f64; LEGS] = core::array::from_fn(|i| q[i] - trim[i]);
        if lost_pose || !is_on {
            return (sent, false);
        }
        let target = self.target.unwrap_or([0.0; LEGS]);
        let check_q: [f64; LEGS] = core::array::from_fn(|i| sent[i] + target[i]);
        if ik
            .forward(&check_q, setpoint, DEFAULT_FK_TOL, DEFAULT_FK_ITERS)
            .is_err()
        {
            if self.frozen {
                return (sent, false);
            }
            self.cur = None;
            self.vel = None;
            self.freeze();
            self.dropped += 1;
            return (sent, true);
        }
        (sent, false)
    }
}

/// The trim freeze's engine side (#1678): `FreezeTrim` freezes without touching the mode (the
/// Stop that sends it already held the machine where it stands, in the host), and the telemetry
/// bit the host reads back is this flag (`is_trim_frozen`).
impl super::tick::ControlEngine {
    /// `EngineCmd::FreezeTrim`: always applies, so the confirming reply is never a refusal.
    pub fn freeze_trim(&mut self) -> bool {
        self.trim.freeze();
        true
    }
}

#[cfg(test)]
#[allow(clippy::unwrap_used)]
mod tests {
    use super::*;

    /// While the trim ramps toward a new target the plate's real crank angle is the read plus where the ramp ends, not where it has got to.
    #[test]
    fn the_frame_is_where_the_ramp_ends_not_where_it_has_got_to() {
        let mut trim = TrimState::new(800.0);
        trim.cal = Some([0.1; LEGS]);
        trim.update(0.0, false, false, &[0.0; LEGS], None);
        assert_eq!(trim.cur, Some([0.1; LEGS]));
        trim.cal = Some([0.3; LEGS]);
        for k in 1..=10 {
            trim.update(f64::from(k) / 800.0, true, false, &[0.0; LEGS], None);
        }
        let cur = trim.cur.unwrap();
        assert!(cur[0] > 0.1 && cur[0] < 0.2, "{cur:?}: not mid-ramp");
        assert_eq!(trim.frame(), [0.3; LEGS]);
    }

    #[test]
    fn with_no_trim_the_frame_is_the_reads() {
        assert_eq!(TrimState::new(800.0).frame(), [0.0; LEGS]);
    }

    /// A freeze holds the trim where it is: brought to rest, it neither ramps on toward the
    /// target nor jumps; every other tick keeps settling it in place.
    #[test]
    fn a_freeze_holds_the_trim_where_it_is() {
        let mut trim = TrimState::new(800.0);
        trim.cal = Some([0.1; LEGS]);
        trim.update(0.0, false, false, &[0.0; LEGS], None);
        trim.cal = Some([0.3; LEGS]);
        for k in 1..=3 {
            trim.update(f64::from(k) / 800.0, true, false, &[0.0; LEGS], None);
        }
        let at_freeze = trim.cur.unwrap();
        assert!(
            at_freeze[0] > 0.1 && at_freeze[0] < 0.3,
            "{at_freeze:?}: not mid-ramp"
        );
        trim.freeze();
        assert!(trim.frozen);
        for k in 4..=23 {
            trim.update(f64::from(k) / 800.0, true, false, &[0.0; LEGS], None);
        }
        let settled = trim.cur.unwrap();
        for k in 24..=43 {
            trim.update(f64::from(k) / 800.0, true, false, &[0.0; LEGS], None);
        }
        assert_eq!(
            trim.cur,
            Some(settled),
            "a frozen trim kept moving after it settled"
        );
        assert!(
            (settled[0] - at_freeze[0]).abs() < (0.3 - at_freeze[0]) / 2.0,
            "{settled:?}: a frozen trim ramped on toward its target"
        );
        trim.freeze();
        assert!(
            trim.frozen && trim.cur == Some(settled),
            "a second freeze moved the trim"
        );
    }
}
