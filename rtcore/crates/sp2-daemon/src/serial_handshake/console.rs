//! The G474's console text (`LOG!`) read off the serial link, out of the frames it is interleaved with.

use std::sync::atomic::{AtomicBool, Ordering};
use std::time::Instant;

use sp2_core::wire::decode;

use crate::os_rt::elapsed_s;
use crate::serial_port::PortFd;

/// Read G474 console text via `LOG!\n`.
pub fn read_diag_log(
    port: &PortFd,
    wait_s: f64,
    origin: Instant,
    shutdown: &AtomicBool,
) -> Result<String, String> {
    let wait = wait_s.clamp(0.05, 5.0);
    port.write_all_bounded(b"LOG!\n", 80)
        .map_err(|e| format!("write LOG!: {e}"))?;
    let mut raw: Vec<u8> = Vec::with_capacity(4096);
    let mut buf = [0u8; 2048];
    let deadline = elapsed_s(origin) + wait;
    while !shutdown.load(Ordering::Relaxed) && elapsed_s(origin) < deadline {
        if port.poll_read(20).map_err(|e| e.to_string())? {
            let n = port.read_nonblock(&mut buf).map_err(|e| e.to_string())?;
            if n > 0 {
                raw.extend_from_slice(&buf[..n]);
                if raw.windows(8).any(|w| w == b"LOG end\n") {
                    break;
                }
            }
        }
    }
    Ok(extract_diag_text(&raw))
}

fn extract_diag_text(raw: &[u8]) -> String {
    let mut out = Vec::new();
    for chunk in raw.split(|&b| b == 0) {
        let start = chunk.len().saturating_sub(512);
        let mut text_end = chunk.len();
        for i in start..chunk.len() {
            if decode(&chunk[i..]).is_ok() {
                text_end = i;
                break;
            }
        }
        out.extend_from_slice(&chunk[..text_end]);
    }
    if let Some(pos) = out.windows(8).position(|w| w == b"LOG end\n") {
        out.truncate(pos + 8);
    }
    String::from_utf8_lossy(&out).into_owned()
}

#[cfg(test)]
mod tests {
    #![allow(clippy::expect_used)]
    use super::*;

    /// LOG! text cut out of a stream of COBS frames. testdata/serial_diag holds the AppC emulator's output (host/emu/applib.py): frames
    /// interleaved with the console text, and the expected text.
    fn diag_bytes(name: &str) -> Vec<u8> {
        let path = format!("{}/testdata/serial_diag/{name}", env!("CARGO_MANIFEST_DIR"));
        std::fs::read(path).expect("a serial_diag fixture")
    }

    fn diag_text(name: &str) -> String {
        String::from_utf8(diag_bytes(name)).expect("ASCII text")
    }

    #[test]
    fn diag_text_comes_out_of_a_stream_of_frames_exactly() {
        let raw = diag_bytes("mixed.bin");
        assert!(raw.contains(&0), "the frames are in the stream");
        assert_eq!(extract_diag_text(&raw), diag_text("mixed.txt"));
    }

    #[test]
    fn diag_a_stream_of_frames_alone_has_no_text() {
        assert_eq!(extract_diag_text(&diag_bytes("frames.bin")), "");
    }

    #[test]
    fn diag_text_alone_is_text() {
        assert_eq!(
            extract_diag_text(&diag_bytes("text.bin")),
            diag_text("text.bin")
        );
    }

    #[test]
    fn diag_text_without_the_terminator_is_all_text() {
        let raw = b"N x|reset=0\nM \nP tick n=0";
        assert_eq!(extract_diag_text(raw), "N x|reset=0\nM \nP tick n=0");
    }

    #[test]
    fn diag_a_frame_between_two_pieces_of_the_text_is_taken_out_and_the_text_joins() {
        let text = diag_bytes("text_reset3.txt");
        let frames = diag_bytes("frames_after.bin");
        let mut raw = text[..128].to_vec();
        raw.extend_from_slice(&frames);
        raw.extend_from_slice(&text[128..]);
        assert_eq!(extract_diag_text(&raw), diag_text("text_reset3.txt"));
    }

    #[test]
    fn diag_bytes_after_the_terminator_are_not_text() {
        let frames = diag_bytes("frames_after.bin");
        assert!(frames.contains(&0), "the frames are in the stream");
        let mut raw = diag_bytes("text_reset3.txt");
        raw.extend_from_slice(&frames[..frames.len() - 7]);
        let got = extract_diag_text(&raw);
        assert_eq!(got, diag_text("text_reset3.txt"));
        assert!(got.ends_with("LOG end\n"));
    }
}
