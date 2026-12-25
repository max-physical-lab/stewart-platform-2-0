//! Continuous command handoff across host source switches (`host/session/switch.py`).
//! Zero heap allocations on the hot path.

use crate::LEGS;

use super::level::ramp;
use crate::tag_grid::FILTER_DT_MAX_S;

/// Maximum residual absorbed by source-switch ramp (0.46 deg in rad).
pub const SWITCH_MAX: f64 = 0.46 * std::f64::consts::PI / 180.0;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct SourceLabel {
    pub is_mode: bool,
    pub pose_known: bool,
}

#[derive(Debug, Clone, Copy, PartialEq)]
pub struct SwitchEvent {
    pub t: f64,
    pub from: Option<SourceLabel>,
    pub to: SourceLabel,
    pub d_deg: [f64; LEGS],
    pub taken: bool,
}

#[derive(Debug, Clone, Copy)]
pub struct SourceSwitch {
    rate: f64,
    label: Option<SourceLabel>,
    last: Option<[f64; LEGS]>,
    t: Option<f64>,
    off: Option<[f64; LEGS]>,
    v: Option<[f64; LEGS]>,
    pub switches: u64,
    pub seen: Option<SwitchEvent>,
}

impl SourceSwitch {
    pub fn new(rate: f64) -> Self {
        Self {
            rate,
            label: None,
            last: None,
            t: None,
            off: None,
            v: None,
            switches: 0,
            seen: None,
        }
    }

    pub fn reset(&mut self) {
        self.label = None;
        self.last = None;
        self.t = None;
        self.off = None;
        self.v = None;
    }

    pub fn step(&mut self, q: [f64; LEGS], label: SourceLabel, on: bool, t: f64) -> [f64; LEGS] {
        if !on {
            self.reset();
            return q;
        }
        let safe_rate = if self.rate.is_finite() && self.rate > 0.0 {
            self.rate
        } else {
            crate::HOST_HZ
        };
        let dt = match self.t {
            None => 1.0 / safe_rate,
            Some(prev_t) if t.is_finite() && prev_t.is_finite() => {
                (t - prev_t).clamp(0.0, FILTER_DT_MAX_S)
            }
            Some(_) => 0.0,
        };
        let Some(last) = self.last else {
            self.label = Some(label);
            self.last = Some(q);
            self.t = Some(t);
            return q;
        };
        if self.label != Some(label) {
            let mut d = [0.0; LEGS];
            let mut max_d = 0.0f64;
            for i in 0..LEGS {
                d[i] = last[i] - q[i];
                let a = d[i].abs();
                if a > max_d || a.is_nan() {
                    max_d = a;
                }
            }
            let taken = max_d <= SWITCH_MAX;
            self.off = taken.then_some(d);
            // An offset still on its way out keeps the speed it has: dropped, the cranks would lose it in one tick (#2010).
            self.v = self.v.filter(|_| taken);
            let mut d_deg = [0.0; LEGS];
            for i in 0..LEGS {
                d_deg[i] = d[i].to_degrees();
            }
            self.switches += 1;
            self.seen = Some(SwitchEvent {
                t,
                from: self.label,
                to: label,
                d_deg,
                taken,
            });
            self.label = Some(label);
        }
        if self.off.is_some() {
            let (no, nv) = ramp(self.off, None, dt, self.v);
            self.off = no;
            self.v = nv;
        }
        let sent = match self.off {
            None => q,
            Some(off) => {
                let mut s = [0.0; LEGS];
                for i in 0..LEGS {
                    s[i] = q[i] + off[i];
                }
                s
            }
        };
        self.last = Some(sent);
        self.t = Some(t);
        sent
    }
}
