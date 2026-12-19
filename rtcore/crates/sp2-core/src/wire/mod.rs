//! PC <-> G474 USB wire codec and streaming byte deframer.

pub mod decode;
pub mod encode;
pub mod framing;
pub mod health;
pub mod msg;

pub use decode::decode;
pub use encode::encode;
pub use framing::{MAX_FRAME, WireError, cobs_decode, cobs_encode, crc16, crc32, frame};
pub use msg::*;

/// The time a TARGET's tag carries: `t` rounded to whole microseconds as `encode` writes it and `decode` reads it back
/// (`host/link/wire.py tag_time`; both round half to even). A tick computes its pose at this time, so the board, which
/// reads the pose at the tag's time, reads the plan and not the plan plus the rounding (max-physical-lab/stewart-platform-2-0#1433).
/// A time `encode` refuses (out of range) is returned as it is.
pub fn tag_time(t: f64) -> f64 {
    encode::to_us(t).map_or(t, decode::from_us)
}

/// Streaming COBS deframer (`host/link/wire.py Decoder`).
#[derive(Debug, Default)]
pub struct Decoder {
    buf: Vec<u8>,
    pub frames: u64,
    /// The frames of `frames` that were STATUS (the link's `status` count, whoever reads them: sp2-daemon link_stats.rs, #1325).
    pub statuses: u64,
    pub bad: u64,
    pub last_error: String,
}

impl Decoder {
    pub fn new() -> Self {
        Self {
            buf: Vec::with_capacity(2 * MAX_FRAME + 16),
            frames: 0,
            statuses: 0,
            bad: 0,
            last_error: String::new(),
        }
    }

    pub fn feed(&mut self, data: &[u8]) -> Vec<WireMsg> {
        let mut out = Vec::new();
        self.buf.extend_from_slice(data);
        while let Some(pos) = self.buf.iter().position(|&b| b == 0) {
            if pos > 0 {
                match decode(&self.buf[..pos]) {
                    Ok(m) => {
                        self.statuses += u64::from(matches!(m, WireMsg::Status(_)));
                        out.push(m);
                        self.frames += 1;
                    }
                    Err(e) => {
                        self.bad += 1;
                        self.last_error = e.0;
                    }
                }
            }
            self.buf.drain(..=pos);
        }
        if self.buf.len() > 2 * MAX_FRAME {
            self.buf.clear();
            self.bad += 1;
            self.last_error = "no frame delimiter".to_string();
        }
        out
    }
}
