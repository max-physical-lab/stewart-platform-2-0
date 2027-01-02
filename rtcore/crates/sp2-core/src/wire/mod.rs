//! PC <-> G474 USB wire codec and streaming byte deframer.

pub mod decode;
mod diag;
pub mod encode;
pub mod framing;
pub mod health;
pub mod msg;

pub use decode::decode;
pub use encode::encode;
pub use framing::{MAX_FRAME, WireError, cobs_decode, cobs_encode, crc16, crc32, frame};
pub use msg::*;

/// The time a TARGET's tag carries: `t` rounded to whole microseconds as `encode` writes it and `decode` reads it back
/// (`hwc/motor/wire.py tag_time`; both round half to even). A tick computes its pose at this time, so the board, which
/// reads the pose at the tag's time, reads the plan and not the plan plus the rounding (max-physical-lab/stewart-platform-2-0#1433).
/// A time `encode` refuses (out of range) is returned as it is.
pub fn tag_time(t: f64) -> f64 {
    encode::to_us(t).map_or(t, decode::from_us)
}

/// Streaming COBS deframer (`hwc/motor/wire.py Decoder`).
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

#[cfg(all(test, machine = "stewart"))]
mod tests {
    use super::*;

    fn unhex(s: &str) -> Vec<u8> {
        (0..s.len())
            .step_by(2)
            .map(|i| {
                let v = u8::from_str_radix(&s[i..i + 2], 16);
                assert!(v.is_ok(), "fixture hex");
                v.unwrap_or(0)
            })
            .collect()
    }

    /// The TARGET golden of tests/fixtures/wire_frames.json.
    const TARGET_GOLDEN: &str =
        "0501d0121301010101010101023f010380be0101023e010101010103c0bf0101044092ed00";

    /// Back-to-back delimiters are empty segments, not bad frames: the golden TARGET after them
    /// still decodes, field by field.
    #[test]
    fn back_to_back_delimiters_before_a_frame_are_not_bad_frames() {
        let mut dec = Decoder::new();
        assert!(dec.feed(b"\x00\x00").is_empty());
        assert_eq!(dec.frames, 0);
        assert_eq!(dec.bad, 0);
        let msgs = dec.feed(&unhex(TARGET_GOLDEN));
        assert_eq!(msgs.len(), 1, "{msgs:?}");
        assert!(
            matches!(&msgs[0], WireMsg::Target(_)),
            "not a TARGET: {:?}",
            msgs[0]
        );
        let WireMsg::Target(t) = &msgs[0] else {
            return;
        };
        assert_eq!(t.tag_s, 1.25);
        assert_eq!(t.q, [0.5, -0.25, 0.125, 0.0, -1.5, 2.0]);
        assert_eq!(dec.frames, 1);
        assert_eq!(dec.bad, 0);
    }

    /// A stream with no delimiter past twice a frame is dropped and counted once, and the next
    /// frame after it decodes (the buffer was cleared, not left holding the noise).
    #[test]
    fn an_overrun_without_a_delimiter_is_counted_and_cleared() {
        let mut dec = Decoder::new();
        let noise = vec![1u8; 2 * MAX_FRAME + 1];
        assert!(dec.feed(&noise).is_empty());
        assert_eq!(dec.bad, 1);
        assert_eq!(dec.last_error, "no frame delimiter");
        let msgs = dec.feed(&unhex(TARGET_GOLDEN));
        assert_eq!(msgs.len(), 1, "{msgs:?}");
        assert_eq!(dec.frames, 1);
        assert_eq!(dec.bad, 1);
    }
}
