//! The G474's console text (`LOG!`) read off the serial link, out of the frames it is interleaved with.

use std::sync::atomic::{AtomicBool, Ordering};
use std::time::Instant;

use sp2_core::wire::{
    Decoder, MAX_FRAME, T_AUXLINE, T_FANST, T_FDIAG, T_HEALTH, T_LIGHTST, T_MPWRST, T_REPLY,
    T_STATUS, WireMsg, decode,
};

use crate::link_clock::LinkTime;
use crate::os_rt::elapsed_s;
use crate::serial_io::session::{ConnState, handle_wire_msg};
use crate::serial_io::{SerialChannels, SerialConfig};
use crate::serial_port::PortFd;
use crate::stop_owed::StopOwed;

/// The kinds a board frame opens with (its decoded first byte): a text byte is ASCII, never one of these.
const BOARD_KINDS: [u8; 8] = [
    T_STATUS, T_REPLY, T_HEALTH, T_AUXLINE, T_FANST, T_MPWRST, T_LIGHTST, T_FDIAG,
];

/// Read G474 console text via `LOG!\n`.
///
/// The word is closed with a zero byte: the board also feeds the word to its frame reader, and the
/// closing zero ends that junk frame there instead of gluing the next command onto it (#2092). Every
/// frame the read passes is handed, in order, to `dec` and on to `handle_wire_msg`, the path a normal
/// read's frames take, so an answer that arrives while the text is read reaches the one who asked
/// (#2092). Text output is unchanged.
#[allow(clippy::too_many_arguments)]
pub(crate) fn read_diag_log(
    port: &PortFd,
    wait_s: f64,
    origin: Instant,
    shutdown: &AtomicBool,
    dec: &mut Decoder,
    cfg: &mut SerialConfig,
    ch: &mut SerialChannels,
    st: &mut ConnState,
    stop: &mut StopOwed,
    link: &mut LinkTime,
) -> Result<String, String> {
    let wait = wait_s.clamp(0.05, 5.0);
    port.write_all_bounded(b"LOG!\n\0", 80)
        .map_err(|e| format!("write LOG!: {e}"))?;
    let mut raw: Vec<u8> = Vec::with_capacity(4096);
    let mut buf = [0u8; 2048];
    let deadline = elapsed_s(origin) + wait;
    let mut done = 0usize;
    while !shutdown.load(Ordering::Relaxed) && elapsed_s(origin) < deadline {
        if port.poll_read(20).map_err(|e| e.to_string())? {
            let n = port.read_nonblock(&mut buf).map_err(|e| e.to_string())?;
            if n > 0 {
                raw.extend_from_slice(&buf[..n]);
                done = hand_over_frames(&raw, done, dec, cfg, ch, st, stop, link);
                if raw.windows(8).any(|w| w == b"LOG end\n") {
                    break;
                }
            }
        }
    }
    // The segment the read ended in may hold the head of a frame whose tail comes in the next normal
    // read: those bytes go to the decoder unterminated, and it holds them for that read (#2092).
    let head = partial_frame_start(&raw[done..]);
    if head < raw.len() - done {
        dec.feed(&raw[done + head..]);
    }
    Ok(extract_diag_text(&raw))
}

/// Hands every frame a complete segment of `raw[done..]` holds to the decoder normal reads use, in
/// the order they came, each decoded message going where a normal read's goes. -> the offset past
/// the last segment handed over.
#[allow(clippy::too_many_arguments)]
fn hand_over_frames(
    raw: &[u8],
    mut done: usize,
    dec: &mut Decoder,
    cfg: &mut SerialConfig,
    ch: &mut SerialChannels,
    st: &mut ConnState,
    stop: &mut StopOwed,
    link: &mut LinkTime,
) -> usize {
    let (rx_s, rx_link_s) = (link.wall_s(), link.now());
    while let Some(end) = raw[done..].iter().position(|&b| b == 0) {
        for msg in feed_segment(dec, &raw[done..done + end]) {
            handle_wire_msg(msg, cfg, ch, st, rx_s, rx_link_s, stop);
        }
        done += end + 1;
    }
    done
}

/// Feeds one complete segment (the bytes before a zero delimiter) to the decoder: the frame in it is
/// its suffix the wire codec decodes, the text before that suffix staying text. A segment with no
/// decoding suffix is the tail of a frame the decoder already holds the head of (cut by an earlier
/// read), so it goes whole and completes that frame there.
fn feed_segment(dec: &mut Decoder, seg: &[u8]) -> Vec<WireMsg> {
    let body = match frame_start(seg) {
        Some(i) => &seg[i..],
        None => seg,
    };
    let mut framed = Vec::with_capacity(body.len() + 1);
    framed.extend_from_slice(body);
    framed.push(0);
    dec.feed(&framed)
}

/// A frame body's COBS is at most `MAX_FRAME` plus its run codes: how far back its start can lie.
const FRAME_TAIL: usize = MAX_FRAME + MAX_FRAME / 254 + 2;

/// Where a segment's frame body starts: the first offset in its last `FRAME_TAIL` bytes whose bytes
/// decode as a whole frame, or None when no suffix decodes.
fn frame_start(seg: &[u8]) -> Option<usize> {
    let start = seg.len().saturating_sub(FRAME_TAIL);
    (start..seg.len()).find(|&i| decode(&seg[i..]).is_ok())
}

/// Where the frame head in the read's last, unterminated segment starts. After `LOG end\n` only
/// frames come, so a head there follows it directly. Without it (the read timed out mid-text) the
/// head is the first suffix that is a COBS prefix opening with a board kind: text before it is ASCII
/// and opens with no kind. -> `seg.len()` when no head is there (all text).
fn partial_frame_start(seg: &[u8]) -> usize {
    if let Some(end) = seg.windows(8).position(|w| w == b"LOG end\n") {
        return end + 8;
    }
    let start = seg.len().saturating_sub(FRAME_TAIL);
    (start..seg.len())
        .find(|&i| is_frame_head(&seg[i..]))
        .unwrap_or(seg.len())
}

fn is_frame_head(seg: &[u8]) -> bool {
    seg.len() >= 2 && BOARD_KINDS.contains(&seg[1]) && cobs_prefix(seg)
}

/// Whether `seg` parses as COBS up to where it ends, the last run possibly cut by the end: the head
/// of a frame the read stopped inside.
fn cobs_prefix(seg: &[u8]) -> bool {
    let (mut i, mut decoded) = (0usize, 0usize);
    while i < seg.len() {
        let code = usize::from(seg[i]);
        if code == 0 {
            return false;
        }
        if i + code > seg.len() {
            return decoded + (seg.len() - i - 1) <= MAX_FRAME;
        }
        decoded += code - 1;
        i += code;
        if i < seg.len() && code != 0xFF {
            decoded += 1; // the zero this run stands for in the body
        }
    }
    decoded <= MAX_FRAME
}

fn extract_diag_text(raw: &[u8]) -> String {
    let mut out = Vec::new();
    for chunk in raw.split(|&b| b == 0) {
        let text_end = frame_start(chunk).unwrap_or(chunk.len());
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
    #[cfg(not(machine = "stewart"))]
    use sp2_core::wire::{BoardState, DriveState};
    use sp2_core::wire::{FanState, Reply, encode};

    /// LOG! text cut out of a stream of COBS frames. testdata/serial_diag holds the console text, and the AppC emulator's output
    /// (host/emu/applib.py): frames interleaved with that text, and the expected text. Those frames are the Stewart's, so another
    /// machine's are made by its own encoder.
    fn diag_bytes(name: &str) -> Vec<u8> {
        let path = format!("{}/testdata/serial_diag/{name}", env!("CARGO_MANIFEST_DIR"));
        std::fs::read(path).expect("a serial_diag fixture")
    }

    fn diag_text(name: &str) -> String {
        String::from_utf8(diag_bytes(name)).expect("ASCII text")
    }

    /// Frames alone, as the board of the machine built for sends them.
    #[cfg(machine = "stewart")]
    fn board_frames(recording: &str) -> Vec<u8> {
        diag_bytes(recording)
    }

    #[cfg(not(machine = "stewart"))]
    fn board_frames(_recording: &str) -> Vec<u8> {
        let status = crate::serial_handshake::tests::board(BoardState::On, DriveState::On, 1);
        let reply = Reply {
            seq: 2,
            ok: true,
            text: String::new(),
        };
        [
            framed(&WireMsg::Status(status)),
            framed(&WireMsg::Reply(reply)),
        ]
        .concat()
    }

    /// Text with frames in it, and the text alone.
    #[cfg(machine = "stewart")]
    fn mixed() -> (Vec<u8>, String) {
        (diag_bytes("mixed.bin"), diag_text("mixed.txt"))
    }

    #[cfg(not(machine = "stewart"))]
    fn mixed() -> (Vec<u8>, String) {
        let text = diag_text("text.bin");
        let mut raw = Vec::new();
        for line in text.split_inclusive('\n') {
            if !line.starts_with("LOG end") {
                raw.extend(board_frames(""));
            }
            raw.extend_from_slice(line.as_bytes());
        }
        (raw, text)
    }

    #[test]
    fn diag_text_comes_out_of_a_stream_of_frames_exactly() {
        let (raw, text) = mixed();
        assert!(raw.contains(&0), "the frames are in the stream");
        assert_eq!(extract_diag_text(&raw), text);
    }

    #[test]
    fn diag_a_stream_of_frames_alone_has_no_text() {
        assert_eq!(extract_diag_text(&board_frames("frames.bin")), "");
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
        let frames = board_frames("frames_after.bin");
        let mut raw = text[..128].to_vec();
        raw.extend_from_slice(&frames);
        raw.extend_from_slice(&text[128..]);
        assert_eq!(extract_diag_text(&raw), diag_text("text_reset3.txt"));
    }

    #[test]
    fn diag_bytes_after_the_terminator_are_not_text() {
        let frames = board_frames("frames_after.bin");
        assert!(frames.contains(&0), "the frames are in the stream");
        let mut raw = diag_bytes("text_reset3.txt");
        raw.extend_from_slice(&frames[..frames.len() - 7]);
        let got = extract_diag_text(&raw);
        assert_eq!(got, diag_text("text_reset3.txt"));
        assert!(got.ends_with("LOG end\n"));
    }

    fn framed(msg: &WireMsg) -> Vec<u8> {
        encode(msg).expect("encodes")
    }

    /// The messages `feed_segment` hands over for every complete segment of `raw`.
    fn handed_over(dec: &mut Decoder, raw: &[u8]) -> Vec<WireMsg> {
        let mut got = Vec::new();
        let mut done = 0usize;
        while let Some(end) = raw[done..].iter().position(|&b| b == 0) {
            got.extend(feed_segment(dec, &raw[done..done + end]));
            done += end + 1;
        }
        got
    }

    #[test]
    fn diag_frames_between_the_text_are_handed_over_in_their_order() {
        let reply = framed(&WireMsg::Reply(Reply {
            seq: 7,
            ok: true,
            text: String::new(),
        }));
        let fan = framed(&WireMsg::FanState(FanState {
            seq: 8,
            level: 500,
            pm: 400,
            duty: 0,
            kick: false,
        }));
        let mut raw = b"text one\n".to_vec();
        raw.extend_from_slice(&reply);
        raw.extend_from_slice(b"text two\n");
        raw.extend_from_slice(&fan);
        raw.extend_from_slice(b"text three\nLOG end\n");
        let mut dec = Decoder::new();
        let got = handed_over(&mut dec, &raw);
        assert_eq!(got.len(), 2, "{got:?}");
        assert!(
            matches!(&got[0], WireMsg::Reply(r) if r.seq == 7 && r.ok),
            "{got:?}"
        );
        assert!(
            matches!(&got[1], WireMsg::FanState(f) if f.seq == 8 && f.level == 500),
            "{got:?}"
        );
        assert_eq!(dec.bad, 0);
        assert_eq!(
            extract_diag_text(&raw),
            "text one\ntext two\ntext three\nLOG end\n"
        );
    }

    #[test]
    fn diag_a_frame_cut_at_the_end_of_the_terminated_read_is_completed_by_the_next_read() {
        let fan = framed(&WireMsg::FanState(FanState {
            seq: 9,
            level: 250,
            pm: 200,
            duty: 100,
            kick: true,
        }));
        let mut raw = b"text one\nLOG end\n".to_vec();
        raw.extend_from_slice(&fan[..9]);
        let mut dec = Decoder::new();
        assert!(handed_over(&mut dec, &raw).is_empty());
        let tail = partial_frame_start(&raw);
        assert_eq!(tail, b"text one\nLOG end\n".len());
        assert!(
            dec.feed(&raw[tail..]).is_empty(),
            "the head alone is no frame"
        );
        let got = dec.feed(&fan[9..]);
        assert_eq!(got.len(), 1, "{got:?}");
        assert!(
            matches!(&got[0], WireMsg::FanState(f) if f.seq == 9 && f.level == 250 && f.kick),
            "{got:?}"
        );
        assert_eq!(dec.bad, 0);
        assert_eq!(extract_diag_text(&raw), "text one\nLOG end\n");
    }

    #[test]
    fn diag_a_frame_cut_at_a_timed_out_reads_end_is_completed_by_the_next_read() {
        let fan = framed(&WireMsg::FanState(FanState {
            seq: 10,
            level: 750,
            pm: 600,
            duty: 0,
            kick: false,
        }));
        let mut raw = b"text yet to end\n".to_vec();
        raw.extend_from_slice(&fan[..11]);
        let mut dec = Decoder::new();
        assert!(handed_over(&mut dec, &raw).is_empty());
        let tail = partial_frame_start(&raw);
        assert_eq!(tail, b"text yet to end\n".len());
        assert!(
            dec.feed(&raw[tail..]).is_empty(),
            "the head alone is no frame"
        );
        let got = dec.feed(&fan[11..]);
        assert_eq!(got.len(), 1, "{got:?}");
        assert!(
            matches!(&got[0], WireMsg::FanState(f) if f.seq == 10 && f.level == 750),
            "{got:?}"
        );
        assert_eq!(dec.bad, 0);
    }
}
