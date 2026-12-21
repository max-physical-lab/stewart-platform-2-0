use std::collections::HashSet;
use std::sync::atomic::{AtomicBool, Ordering};
use std::time::Instant;

use sp2_core::engine::StatusSnapshot;
use sp2_core::wire::*;

use crate::event_tx::EventTx;
use crate::os_rt::elapsed_s;
use crate::protocol::IpcEvent;
use crate::serial_io::{SerialChannels, SerialConfig, drain_offline, to_snapshot};
use crate::serial_port::PortFd;
use crate::stop_owed::{self, StopCause, StopEnd};

use super::{CONNECT_TIMEOUT_S, MPWR_QUERY, REPLY_TIMEOUT_S};

#[allow(clippy::too_many_arguments)]
pub fn handshake(
    port: &PortFd,
    ch: &mut SerialChannels,
    cfg: &mut SerialConfig,
    dec: &mut Decoder,
    seq: &mut u16,
    probes: &mut ProbeSeqs,
    origin: Instant,
    shutdown: &AtomicBool,
) -> Result<(StatusSnapshot, Option<bool>), String> {
    // The first STATUS before anything is sent: nothing goes to a board whose state is not known (main's linksup.py `_connect`).
    // The probe after it: its reply would otherwise queue behind the STATUS frames the board streams before the host reads (the fake
    // G474's pty backlog, a probe reply 0.5 s late: REPLY_TIMEOUT_S).
    let first = wait_for_status(port, dec, origin, CONNECT_TIMEOUT_S, shutdown, ch, cfg)?;
    let probe = connect_probe(port, dec, probes, origin, shutdown, ch, cfg)?;
    if let Some(want_fw) = cfg.expected_fw
        && first.fw != want_fw
    {
        return Err(format!(
            "firmware {:#010x} != expected {want_fw:#010x}",
            first.fw
        ));
    }
    let want_crc = cfg.expected_crc();
    let mut latest = first;
    let mut mpwr_on: Option<bool> = None;
    if latest.cfg != want_crc && !cfg.adoptable.contains(&latest.cfg) {
        let mut dark = false;
        if latest.cfg == 0 && latest.board_state == BoardState::Fault && latest.all_drives_off() {
            // The motor supply is confirmed off before a dark boot is accepted: the connect probe's MPWR_STATE, answered after the open.
            mpwr_on = Some(probe.on);
            dark = !probe.on;
        }
        if !dark {
            let can_cfg = matches!(latest.board_state, BoardState::Off | BoardState::Booting)
                && !latest.drives.contains(&DriveState::On);
            if !can_cfg {
                return Err(format!(
                    "refused CONFIG while {:?} with foreign cfg {:#010x}",
                    latest.board_state, latest.cfg
                ));
            }
            *seq = seq.wrapping_add(1);
            let cmd = WireMsg::Config(ConfigCmd {
                seq: *seq,
                addr: cfg.addr,
                sign: cfg.sign,
                turns: cfg.turns,
                current: cfg.current,
                q_ref: cfg.q_ref,
            });
            let bytes = encode(&cmd).map_err(|e| e.0)?;
            port.write_all_bounded(&bytes, 100)
                .map_err(|e| format!("write CONFIG: {e}"))?;
            let rep = wait_for_reply(port, dec, *seq, origin, REPLY_TIMEOUT_S, shutdown, ch, cfg)?;
            if !rep.ok {
                return Err(format!("CONFIG refused: {}", rep.text));
            }
            latest = wait_for_status_matching(
                port,
                dec,
                origin,
                CONNECT_TIMEOUT_S,
                shutdown,
                ch,
                cfg,
                |s| s.cfg == want_crc,
            )?;
        }
    }

    let need_stop = matches!(latest.board_state, BoardState::On | BoardState::Enabling)
        || (latest.board_state == BoardState::Booting && latest.drives.contains(&DriveState::On));
    if need_stop {
        let found = latest.board_state;
        let was_booting = found == BoardState::Booting;
        // The stop's outcome goes to the host as it is known (#1303): not written, no reply, or the board's answer.
        let failed = |events: &mut EventTx<IpcEvent>, why: String| {
            let _ = events.push(stop_owed::outcome(
                StopCause::Connect,
                StopEnd::Failed,
                format!("found {found:?} at connect: {why}"),
            ));
            why
        };
        *seq = seq.wrapping_add(1);
        let bytes = encode(&WireMsg::Power(PowerCmd {
            seq: *seq,
            action: PowerAction::Stop,
            leg: None,
        }))
        .map_err(|e| failed(&mut ch.event_tx, e.0))?;
        port.write_resync_frame(&bytes, 100)
            .map_err(|e| failed(&mut ch.event_tx, format!("write startup stop: {e}")))?;
        let rep = wait_for_reply(port, dec, *seq, origin, REPLY_TIMEOUT_S, shutdown, ch, cfg)
            .map_err(|e| {
                failed(
                    &mut ch.event_tx,
                    format!("startup stop written, no reply: {e}"),
                )
            })?;
        let _ = ch.event_tx.push(stop_owed::answered(
            StopCause::Connect,
            rep.ok,
            &format!("found {found:?} at connect; {}", rep.text),
        ));
        if !rep.ok && !was_booting {
            return Err(format!("startup stop refused: {}", rep.text));
        }
        latest = wait_for_status_matching(
            port,
            dec,
            origin,
            CONNECT_TIMEOUT_S,
            shutdown,
            ch,
            cfg,
            |s| s.board_state != BoardState::On,
        )?;
    }
    Ok((latest, mpwr_on))
}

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
fn connect_probe(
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

fn wait_for_status(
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
fn wait_for_status_matching(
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
                    let snap = to_snapshot(&s);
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
fn wait_for_reply(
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

#[cfg(test)]
mod tests {
    #![allow(clippy::expect_used)]
    use sp2_core::LEGS;

    use super::*;
    use crate::serial_handshake::tests::{board, serial};

    /// #1484: the handshake judges the board only by a STATUS decoded after the answer to its own connect probe. The board is On. Before the
    /// open the port holds Off STATUS frames and an MPWR_STATE with the probe's very seq (an earlier connection's answer): the drain must read
    /// them off, undecoded. After the open, frames the drain cannot reach still come first (layers below the tty): an MPWR_STATE with another
    /// seq and three Off STATUS frames with new seqs, each in its own read. Then the board answers the probe and streams On. The startup stop
    /// must be written.
    #[test]
    fn the_handshake_judges_the_board_only_after_the_answer_to_its_own_probe() {
        use std::sync::Arc;
        use std::sync::atomic::AtomicUsize;
        use std::time::Duration;
        const PROBE: u16 = 0x5a5a;
        const EARLIER_PROBE: u16 = 0x1234;
        let mut cfg = serial([0; LEGS]);
        let crc = cfg.expected_crc();
        let pty = crate::serial_port::TestPty::open();
        let (master, slave, path) = (pty.master, pty.slave, pty.path.clone());
        let put = move |msg: &WireMsg| {
            let b = encode(msg).expect("encode");
            // SAFETY: write to the open master fd from a valid buffer.
            let n = unsafe { libc::write(master, b.as_ptr().cast(), b.len()) };
            assert_eq!(n, b.len() as isize, "write to the pty");
        };
        let status = move |seq: u16, state: BoardState| {
            let mut s = board(state, DriveState::On, crc);
            s.seq = seq;
            if state == BoardState::Off {
                s.status.drives = [DriveState::Off; LEGS];
            }
            WireMsg::Status(s)
        };
        let answer = |seq: u16| {
            WireMsg::MpwrState(MpwrState {
                seq,
                on: true,
                ms: 0,
                dwell_ms: 0,
            })
        };
        // Before the open: what nobody read while the board was off, and the probe seq's answer from an earlier connection.
        let past = [
            status(1, BoardState::Off),
            answer(PROBE),
            status(2, BoardState::Off),
        ];
        past.iter().for_each(&put);
        let want: usize = past.iter().map(|m| encode(m).expect("encode").len()).sum();
        // The port holds them at the open: a Linux pty may still be handing them to the line discipline (`held_after`).
        assert_eq!(
            crate::serial_port::held_after(slave, want),
            want,
            "the pty holds what was written"
        );
        let port = PortFd::open(&path, None).expect("open the pty");
        let stops = Arc::new(AtomicUsize::new(0));
        let done = Arc::new(AtomicBool::new(false));
        let fake = {
            let (stops, done) = (Arc::clone(&stops), Arc::clone(&done));
            std::thread::spawn(move || {
                let mut dec = Decoder::new();
                let mut buf = [0u8; 512];
                let (mut seq, mut state, mut heard) = (10u16, BoardState::On, false);
                while !done.load(Ordering::Relaxed) {
                    // SAFETY: read from the open master fd into a valid buffer (O_NONBLOCK is not set: poll first).
                    let mut pfd = libc::pollfd {
                        fd: master,
                        events: libc::POLLIN,
                        revents: 0,
                    };
                    let n = if unsafe { libc::poll(&mut pfd, 1, 2) } > 0 {
                        unsafe { libc::read(master, buf.as_mut_ptr().cast(), buf.len()) }
                    } else {
                        0
                    };
                    for msg in dec.feed(&buf[..n.max(0) as usize]) {
                        match msg {
                            WireMsg::Mpwr(q) => {
                                if !heard {
                                    // What the drain could not reach comes first, each frame in its own read.
                                    heard = true;
                                    for m in [
                                        answer(EARLIER_PROBE),
                                        status(3, BoardState::Off),
                                        status(4, BoardState::Off),
                                        status(5, BoardState::Off),
                                    ] {
                                        put(&m);
                                        std::thread::sleep(Duration::from_millis(30));
                                    }
                                }
                                put(&answer(q.seq));
                            }
                            WireMsg::Power(p) if p.action == PowerAction::Stop => {
                                stops.fetch_add(1, Ordering::Relaxed);
                                state = BoardState::Stopped;
                                put(&WireMsg::Reply(Reply {
                                    seq: p.seq,
                                    ok: true,
                                    text: String::new(),
                                }));
                            }
                            _ => {}
                        }
                    }
                    // A G474 streams STATUS whether or not it is asked (the host waits for the first one before it sends anything).
                    seq = seq.wrapping_add(1);
                    put(&status(seq, state));
                }
            })
        };
        let (mut ch, _ipc, _events) = crate::serial_io::offline_tests::channels();
        let mut probes = ProbeSeqs::drawing(|| PROBE);
        let got = handshake(
            &port,
            &mut ch,
            &mut cfg,
            &mut Decoder::new(),
            &mut 0,
            &mut probes,
            Instant::now(),
            &AtomicBool::new(false),
        );
        done.store(true, Ordering::Relaxed);
        fake.join().expect("the fake board");
        drop(port);
        pty.close();
        let (snap, _) = got.expect("the handshake");
        assert_eq!(
            stops.load(Ordering::Relaxed),
            1,
            "the board is On: the startup stop must be written once"
        );
        assert_eq!(snap.board_state, BoardState::Stopped);
    }

    /// #1565: a board whose first STATUS carries another firmware than the expected one is refused at connect, before any CONFIG is written.
    /// The incident's pair: the board reported 0x9902286B, the calibration's meta.fw was 0xA4D43B18.
    #[test]
    fn a_connect_to_another_firmware_is_refused_before_any_config() {
        use std::sync::Arc;
        const PROBE: u16 = 0x5a5a;
        let mut cfg = serial([0; LEGS]);
        cfg.expected_fw = Some(0xA4D4_3B18);
        let pty = crate::serial_port::TestPty::open();
        let (master, path) = (pty.master, pty.path.clone());
        let mut first = board(BoardState::Off, DriveState::Off, 0x98F1_7F56);
        first.fw = 0x9902_286B;
        // The fake board streams the STATUS from the start and answers each connect probe (the query's own seq), as the G474 does.
        let done = Arc::new(AtomicBool::new(false));
        let fake = {
            let done = Arc::clone(&done);
            std::thread::spawn(move || {
                let mut dec = Decoder::new();
                let mut buf = [0u8; 512];
                while !done.load(Ordering::Relaxed) {
                    // SAFETY: read from the open master fd into a valid buffer (poll first: O_NONBLOCK is not set).
                    let mut pfd = libc::pollfd {
                        fd: master,
                        events: libc::POLLIN,
                        revents: 0,
                    };
                    let n = if unsafe { libc::poll(&mut pfd, 1, 2) } > 0 {
                        unsafe { libc::read(master, buf.as_mut_ptr().cast(), buf.len()) }
                    } else {
                        0
                    };
                    for msg in dec.feed(&buf[..n.max(0) as usize]) {
                        if let WireMsg::Mpwr(q) = msg {
                            let b = encode(&WireMsg::MpwrState(MpwrState {
                                seq: q.seq,
                                on: false,
                                ms: 0,
                                dwell_ms: 0,
                            }))
                            .expect("encode");
                            // SAFETY: write to the open master fd from a valid buffer.
                            unsafe { libc::write(master, b.as_ptr().cast(), b.len()) };
                        }
                    }
                    // The board streams STATUS from the start, as the G474 does: the handshake waits for the first STATUS before its probe.
                    {
                        let b = encode(&WireMsg::Status(first.clone())).expect("encode");
                        // SAFETY: write to the open master fd from a valid buffer.
                        unsafe { libc::write(master, b.as_ptr().cast(), b.len()) };
                    }
                }
            })
        };
        let port = PortFd::open(&path, None).expect("open the pty");
        let (mut ch, _ipc, _events) = crate::serial_io::offline_tests::channels();
        let got = handshake(
            &port,
            &mut ch,
            &mut cfg,
            &mut Decoder::new(),
            &mut 0,
            &mut ProbeSeqs::drawing(|| PROBE),
            Instant::now(),
            &AtomicBool::new(false),
        );
        done.store(true, Ordering::Relaxed);
        fake.join().expect("the fake board");
        drop(port);
        pty.close();
        let why = got.expect_err("the handshake must refuse another firmware");
        assert_eq!(why, "firmware 0x9902286b != expected 0xa4d43b18");
    }

    /// The host sends nothing to a board before its first STATUS (main's linksup.py `_connect`: "nothing is sent to a machine whose state
    /// is not known"). This board streams from the start, as a G474 does, and answers only what it is asked; the host's bytes are
    /// counted on the master at 30 ms, before the board's first STATUS is a moment old.
    #[test]
    fn the_handshake_sends_nothing_before_the_first_status() {
        use std::sync::Arc;
        use std::sync::atomic::AtomicBool as Flag;
        use std::time::Duration;
        let mut cfg = serial([0; LEGS]);
        let crc = cfg.expected_crc();
        let pty = crate::serial_port::TestPty::open();
        let (master, path) = (pty.master, pty.path.clone());
        let port = PortFd::open(&path, None).expect("open the pty");
        let done = Arc::new(Flag::new(false));
        let early = Arc::new(Flag::new(false));
        let fake = {
            let (done, early) = (Arc::clone(&done), Arc::clone(&early));
            std::thread::spawn(move || {
                let write = |msg: &WireMsg| {
                    let b = encode(msg).expect("encode");
                    // SAFETY: write to the open master fd from a valid buffer.
                    let n = unsafe { libc::write(master, b.as_ptr().cast(), b.len()) };
                    assert_eq!(n, b.len() as isize, "write to the pty");
                };
                std::thread::sleep(Duration::from_millis(30));
                let mut pending: libc::c_int = 0;
                // SAFETY: FIONREAD on the master counts the bytes the host wrote that nobody has read yet.
                unsafe { libc::ioctl(master, libc::FIONREAD, &mut pending) };
                early.store(pending > 0, Ordering::Relaxed);
                let mut dec = Decoder::new();
                let mut buf = [0u8; 512];
                let mut seq = 1u16;
                while !done.load(Ordering::Relaxed) {
                    let mut s = board(BoardState::Off, DriveState::On, crc);
                    s.seq = seq;
                    s.status.drives = [DriveState::Off; LEGS];
                    write(&WireMsg::Status(s));
                    seq = seq.wrapping_add(1);
                    let mut pfd = libc::pollfd {
                        fd: master,
                        events: libc::POLLIN,
                        revents: 0,
                    };
                    // SAFETY: poll the master fd for input, then read it into a valid buffer.
                    if unsafe { libc::poll(&mut pfd, 1, 10) } > 0 {
                        let n = unsafe { libc::read(master, buf.as_mut_ptr().cast(), buf.len()) };
                        for msg in dec.feed(&buf[..n.max(0) as usize]) {
                            if let WireMsg::Mpwr(m) = msg {
                                write(&WireMsg::MpwrState(MpwrState {
                                    seq: m.seq,
                                    on: false,
                                    ms: 0,
                                    dwell_ms: 0,
                                }));
                            }
                        }
                    }
                }
            })
        };
        let (mut ch, _ipc, _events) = crate::serial_io::offline_tests::channels();
        let mut probes = ProbeSeqs::drawing(|| 0x5a5a);
        let got = handshake(
            &port,
            &mut ch,
            &mut cfg,
            &mut Decoder::new(),
            &mut 0,
            &mut probes,
            Instant::now(),
            &AtomicBool::new(false),
        );
        done.store(true, Ordering::Relaxed);
        fake.join().expect("the board");
        drop(port);
        pty.close();
        assert!(
            got.is_ok(),
            "the handshake with a streaming board: {:?}",
            got.as_ref().err()
        );
        assert!(
            !early.load(Ordering::Relaxed),
            "the host wrote before the board's first STATUS"
        );
    }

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
