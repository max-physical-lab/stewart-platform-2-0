use sp2_core::LEGS;

use super::telemetry::read_f64;

/// One 800 Hz tape sample streamed in batches from `rt-tick` -> `ipc-bridge` -> Python recorder.
#[derive(Debug, Clone, Copy)]
pub struct TapeSample {
    pub t_s: f64,
    pub q_cmd: [f32; LEGS],
    pub q_read: [f32; LEGS],
    pub status_seq: u16,
    pub board_state: u8,
    pub qok: u8,
    /// Each drive's encoder read time in the STATUS `status_seq` names (G474 s; NaN: none), as the telemetry's `t_read` (#1327).
    pub t_read: [f64; LEGS],
    /// The tick's link time, as the telemetry's `link_s` (NaN: unknown).
    pub link_s: f64,
    /// Engine setpoint on this tick (mm, degrees). A later guard can reject sending it.
    pub pose: [f64; LEGS],
    /// The age of the command the plate is following on this tick, ms, as the telemetry's `aim_age_ms` (NaN: no pose stream is followed).
    pub aim_age_ms: f32,
}

pub const TAPE_SAMPLE_BYTES: usize = 8 + 24 + 24 + 4 + 6 * 8 + 8 + 6 * 8 + 4;

impl TapeSample {
    pub fn encode_into(&self, out: &mut Vec<u8>) {
        out.extend_from_slice(&self.t_s.to_le_bytes());
        for v in self.q_cmd {
            out.extend_from_slice(&v.to_le_bytes());
        }
        for v in self.q_read {
            out.extend_from_slice(&v.to_le_bytes());
        }
        out.extend_from_slice(&self.status_seq.to_le_bytes());
        out.push(self.board_state);
        out.push(self.qok);
        for v in self.t_read {
            out.extend_from_slice(&v.to_le_bytes());
        }
        out.extend_from_slice(&self.link_s.to_le_bytes());
        for v in self.pose {
            out.extend_from_slice(&v.to_le_bytes());
        }
        out.extend_from_slice(&self.aim_age_ms.to_le_bytes());
    }
}

pub fn decode_fast_target(payload: &[u8]) -> Option<([f64; LEGS], f64, Option<f64>)> {
    if !matches!(payload.len(), 56 | 64) {
        return None;
    }
    let mut at = 0;
    let arr = core::array::from_fn(|_| read_f64(payload, &mut at));
    let ttl_s = read_f64(payload, &mut at);
    if !arr.iter().all(|v| v.is_finite()) || !ttl_s.is_finite() || ttl_s <= 0.0 {
        return None;
    }
    let exposure_s = (payload.len() == 64).then(|| read_f64(payload, &mut at));
    if exposure_s.is_some_and(|t| !t.is_finite()) {
        return None;
    }
    Some((arr, ttl_s, exposure_s))
}

#[cfg(test)]
#[allow(clippy::unwrap_used, clippy::expect_used)]
mod tests {
    use super::*;

    #[test]
    fn a_tape_sample_is_its_size_and_ends_with_the_read_times_the_link_time_the_pose_and_the_age() {
        let t_read = [1.0, 1.5, 1.25, 1.75, 1.125, 1.875];
        let mut out = Vec::new();
        TapeSample {
            t_s: 9.0,
            q_cmd: [0.0; LEGS],
            q_read: [0.0; LEGS],
            status_seq: 7,
            board_state: 3,
            qok: 0x3F,
            t_read,
            link_s: 2.25,
            pose: [3.0; LEGS],
            aim_age_ms: 12.5,
        }
        .encode_into(&mut out);
        assert_eq!(out.len(), TAPE_SAMPLE_BYTES);
        let (words, age) = out[TAPE_SAMPLE_BYTES - 108..].as_chunks::<8>();
        let tail: Vec<f64> = words.iter().map(|b| f64::from_le_bytes(*b)).collect();
        assert_eq!(tail[..LEGS], t_read);
        assert_eq!(tail[LEGS], 2.25);
        assert_eq!(tail[LEGS + 1..], [3.0; LEGS]);
        assert_eq!(age, 12.5f32.to_le_bytes());
    }
}
