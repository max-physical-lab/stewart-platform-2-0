//! Encapsulated trim state (zero-error calibration + backlash ramp + Stop freeze).
//! Keeps trim invariants in one owner so a Stop freeze never leaks across sessions (#145, #563).

use crate::LEGS;
use crate::kin::{CrankIK, DEFAULT_FK_ITERS, DEFAULT_FK_TOL, LashIK};
use crate::safety::{ramp, settle};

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

    pub fn update(
        &mut self,
        t: f64,
        is_on: bool,
        lost_pose: bool,
        setpoint: &[f64; LEGS],
        lash: Option<&LashIK>,
    ) {
        let max_dt = 4.0 / self.rate_hz;
        let dt = if !t.is_finite() {
            0.0
        } else {
            match self.last_t {
                None => 1.0 / self.rate_hz,
                Some(prev) => {
                    let raw = t - prev;
                    if raw.is_finite() {
                        raw.clamp(0.0, max_dt)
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
            return;
        }
        if self.cur.is_none() && want.is_none() {
            self.vel = None;
            return;
        }
        if !is_on || lost_pose {
            self.cur = want;
            self.vel = None;
            return;
        }
        let (nt, nv) = ramp(self.cur, want, dt, self.vel);
        self.cur = nt;
        self.vel = nv;
    }

    /// Apply `-cur` to commanded crank angles and verify FK closure on `sent + target`.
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
            self.cal = None;
            self.vel = None;
            self.dropped += 1;
            return (sent, true);
        }
        (sent, false)
    }
}
