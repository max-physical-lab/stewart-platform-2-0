use std::collections::HashSet;
use std::sync::atomic::{AtomicBool, Ordering};
use std::time::Instant;

use sp2_core::engine::StatusSnapshot;
use sp2_core::wire::*;

use crate::os_rt::elapsed_s;
use crate::serial_io::local::drain_offline;
use crate::serial_io::{SerialChannels, SerialConfig, to_snapshot};
use crate::serial_port::PortFd;

use super::{MPWR_QUERY, REPLY_TIMEOUT_S};

/// The connect probe (#1484): the handshake judges the board only by a STATUS it provably sent after the port was opened. What the host
/// held from before the open is read off and never decoded (`PortFd::open`, `drain_held`), but nothing bounds what the layers below the
/// tty (the macOS CDC driver, IOKit, a pending USB transfer) still deliver after it. So the handshake writes an MPWR_QUERY after the open and
/// waits for the MPWR_STATE that answers its seq: the board sent that answer after it read the query, and the link is one FIFO byte stream,
/// so every STATUS decoded after it was sent after the open (`wait_for_status`, the caller). A STATUS or an answer decoded before it is not
/// judged.
///
/// The seq: a stale MPWR_STATE from an earlier connection must not pass for the answer. Each probe's seq is drawn at random (`ProbeSeqs`) and
/// is never one an earlier probe of this process used, so a stale answer to an earlier probe cannot match. Any other stale MPWR_STATE (one
/// answering an earlier process's probe, or an ordinary MPWR command of this process's `seq` counter, `power motor on|off`) matches only if
/// the draw equals its seq, with chance 2^-16, and only if it outlived the drain. The query changes nothing on the board (`fw_mpwr_set`:
/// FW_MPWR_QUERY).
///
/// No answer within REPLY_TIMEOUT_S, the bound on any command's REPLY: the handshake fails, the link stays down, and the serial thread
/// reconnects with its backoff (a board still booting answers a later probe).
pub(super) fn connect_probe(
    port: &PortFd,
    dec: &mut Decoder,
    probes: &mut ProbeSeqs,
    origin: Instant,
    shutdown: &AtomicBool,
    ch: &mut SerialChannels,
    cfg: &mut SerialConfig,
) -> Result<MpwrState, String> {
    let seq = probes.draw_unused();
    let bytes = encode(&WireMsg::Mpwr(MpwrCmd {
        seq,
        level: MPWR_QUERY,
    }))
    .map_err(|e| e.0)?;
    port.write_all_bounded(&bytes, 100)
        .map_err(|e| format!("write connect probe: {e}"))?;
    wait_for_mpwr(port, dec, seq, origin, REPLY_TIMEOUT_S, shutdown, ch, cfg)
        .map_err(|e| format!("connect probe unanswered: {e}"))
}

/// The seqs of the connect probes (`connect_probe`): random, and never one an earlier probe of this process used.
pub struct ProbeSeqs {
    used: HashSet<u16>,
    draw: Box<dyn FnMut() -> u16 + Send>,
}

impl Default for ProbeSeqs {
    fn default() -> Self {
        Self::drawing(random_u16)
    }
}

impl ProbeSeqs {
    /// Probe seqs from `draw` (tests: a fixed sequence).
    pub fn drawing(draw: impl FnMut() -> u16 + Send + 'static) -> Self {
        Self {
            used: HashSet::new(),
            draw: Box::new(draw),
        }
    }

    /// The next probe's seq: a draw no earlier probe of this process used (once all 2^16 are used they are forgotten and drawing starts over).
    pub fn draw_unused(&mut self) -> u16 {
        if self.used.len() > usize::from(u16::MAX) {
            self.used.clear();
        }
        loop {
            let s = (self.draw)();
            if self.used.insert(s) {
                return s;
            }
        }
    }
}

/// A random u16 from the standard library's OS-seeded hasher keys (no RNG dependency).
fn random_u16() -> u16 {
    use std::hash::{BuildHasher, Hasher};
    let mut h = std::collections::hash_map::RandomState::new().build_hasher();
    h.write_u128(
        std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .map_or(0, |d| d.as_nanos()),
    );
    (h.finish() >> 16) as u16
}

pub(super) fn wait_for_status(
    port: &PortFd,
    dec: &mut Decoder,
    origin: Instant,
    timeout_s: f64,
    shutdown: &AtomicBool,
    ch: &mut SerialChannels,
    cfg: &mut SerialConfig,
) -> Result<StatusSnapshot, String> {
    wait_for_status_matching(port, dec, origin, timeout_s, shutdown, ch, cfg, |_| true)
}

#[allow(clippy::too_many_arguments)]
pub(super) fn wait_for_status_matching(
    port: &PortFd,
    dec: &mut Decoder,
    origin: Instant,
    timeout_s: f64,
    shutdown: &AtomicBool,
    ch: &mut SerialChannels,
    cfg: &mut SerialConfig,
    pred: impl Fn(&StatusSnapshot) -> bool,
) -> Result<StatusSnapshot, String> {
    let deadline = elapsed_s(origin) + timeout_s;
    let mut buf = [0u8; 2048];
    while !shutdown.load(Ordering::Relaxed) && elapsed_s(origin) < deadline {
        // The IPC is served while the board is awaited: a client's request gets its answer within a poll slice (#1466).
        drain_offline(ch, cfg, "link offline");
        if port.poll_read(10).map_err(|e| e.to_string())? {
            let n = port.read_nonblock(&mut buf).map_err(|e| e.to_string())?;
            for msg in dec.feed(&buf[..n]) {
                if let WireMsg::Status(s) = msg {
                    let snap = to_snapshot(&s, &mut ch.turned);
                    if pred(&snap) {
                        return Ok(snap);
                    }
                }
            }
        }
    }
    Err("no matching STATUS received before handshake timeout".to_string())
}

#[allow(clippy::too_many_arguments)]
pub(super) fn wait_for_reply(
    port: &PortFd,
    dec: &mut Decoder,
    want_seq: u16,
    origin: Instant,
    timeout_s: f64,
    shutdown: &AtomicBool,
    ch: &mut SerialChannels,
    cfg: &mut SerialConfig,
) -> Result<Reply, String> {
    let deadline = elapsed_s(origin) + timeout_s;
    let mut buf = [0u8; 2048];
    while !shutdown.load(Ordering::Relaxed) && elapsed_s(origin) < deadline {
        // The IPC is served while the board is awaited: a client's request gets its answer within a poll slice (#1466).
        drain_offline(ch, cfg, "link offline");
        if port.poll_read(10).map_err(|e| e.to_string())? {
            let n = port.read_nonblock(&mut buf).map_err(|e| e.to_string())?;
            for msg in dec.feed(&buf[..n]) {
                if let WireMsg::Reply(r) = msg
                    && r.seq == want_seq
                {
                    return Ok(r);
                }
            }
        }
    }
    Err(format!("no REPLY for seq {want_seq} within {timeout_s} s"))
}

#[allow(clippy::too_many_arguments)]
fn wait_for_mpwr(
    port: &PortFd,
    dec: &mut Decoder,
    want_seq: u16,
    origin: Instant,
    timeout_s: f64,
    shutdown: &AtomicBool,
    ch: &mut SerialChannels,
    cfg: &mut SerialConfig,
) -> Result<MpwrState, String> {
    let deadline = elapsed_s(origin) + timeout_s;
    let mut buf = [0u8; 2048];
    while !shutdown.load(Ordering::Relaxed) && elapsed_s(origin) < deadline {
        // The IPC is served while the board is awaited: a client's request gets its answer within a poll slice (#1466).
        drain_offline(ch, cfg, "link offline");
        if port.poll_read(10).map_err(|e| e.to_string())? {
            let n = port.read_nonblock(&mut buf).map_err(|e| e.to_string())?;
            for msg in dec.feed(&buf[..n]) {
                if let WireMsg::MpwrState(m) = msg
                    && m.seq == want_seq
                {
                    return Ok(m);
                }
            }
        }
    }
    Err(format!("no MPWR_STATE for seq {want_seq}"))
}

#[cfg(all(test, machine = "stewart"))]
mod tests {
    #![allow(clippy::expect_used)]

    use super::*;
    /// The probe seqs never repeat within a process, whatever the draw gives (#1484: a stale answer to an earlier probe cannot match).
    #[test]
    fn a_probe_seq_is_never_one_this_process_used() {
        let mut draws = [7u16, 7, 7, 9, 7, 9, 11].into_iter();
        let mut probes = ProbeSeqs::drawing(move || draws.next().expect("a draw"));
        assert_eq!(
            [
                probes.draw_unused(),
                probes.draw_unused(),
                probes.draw_unused()
            ],
            [7, 9, 11]
        );
    }
}
