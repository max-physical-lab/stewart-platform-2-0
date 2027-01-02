//! An endless axis on the wire: one turn, (-pi, pi], whose rounding as f32 is that of half a turn however far the axis has turned. A receiver
//! takes each angle as the one nearest its last.

use std::f64::consts::{PI, TAU};

use crate::AXES;
use crate::engine::StatusSnapshot;

/// `q` (rad) within (-pi, pi].
pub fn wire_rad(q: f64) -> f64 {
    q - TAU * ((q - PI) / TAU).ceil()
}

/// The total angle of each axis, counted from its first read.
#[derive(Debug, Clone, Copy, Default)]
pub struct Unwrap {
    last: [Option<f64>; AXES],
}

impl Unwrap {
    /// `st` with each known read (`qok`) replaced by the total angle nearest the last one; a read that names the angle it already holds is
    /// left as it is, so the same frame may be taken twice.
    pub fn status(&mut self, mut st: StatusSnapshot) -> StatusSnapshot {
        for i in 0..AXES {
            if st.qok & (1 << i) == 0 || !st.q_rad[i].is_finite() {
                continue;
            }
            if let Some(last) = self.last[i] {
                st.q_rad[i] = last + wire_rad(st.q_rad[i] - last);
            }
            self.last[i] = Some(st.q_rad[i]);
        }
        st
    }
}
