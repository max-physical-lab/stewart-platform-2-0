use std::sync::atomic::AtomicBool;
use std::time::Instant;

use sp2_core::engine::StatusSnapshot;
use sp2_core::wire::*;

use crate::event_tx::EventTx;
use crate::protocol::IpcEvent;
use crate::serial_io::{SerialChannels, SerialConfig};
use crate::serial_port::PortFd;
use crate::stop_owed::{self, StopCause, StopEnd};

use super::probe::{
    ProbeSeqs, connect_probe, wait_for_reply, wait_for_status, wait_for_status_matching,
};
use super::{CONNECT_TIMEOUT_S, REPLY_TIMEOUT_S};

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
    // G474's pty backlog, a probe reply 0.5 s late: REPLY_TIMEOUT_S). That first STATUS is never judged: it can be one the board queued
    // before the port opened. Only the next STATUS, decoded after the probe's answer, was surely sent after the open (probe.rs).
    wait_for_status(port, dec, origin, CONNECT_TIMEOUT_S, shutdown, ch, cfg)?;
    let probe = connect_probe(port, dec, probes, origin, shutdown, ch, cfg)?;
    let judged = wait_for_status(port, dec, origin, CONNECT_TIMEOUT_S, shutdown, ch, cfg)?;
    if let Some(want_fw) = cfg.expected_fw
        && judged.fw != want_fw
    {
        return Err(format!(
            "firmware {:#010x} != expected {want_fw:#010x}",
            judged.fw
        ));
    }
    let want_crc = cfg.expected_crc();
    let mut latest = judged;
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

#[cfg(all(test, machine = "stewart"))]
mod tests {
    #![allow(clippy::expect_used)]
    use std::sync::atomic::Ordering;

    use sp2_core::AXES;

    use super::*;
    use crate::serial_handshake::tests::{board, serial};

    /// A board that holds frames from before the open, delivered after it, the way the board's USB queue delivers: STATUS frames in
    /// state `old` and the answer to an earlier connection's probe. It answers the connect probe, and then streams `after` (None:
    /// nothing more). -> (startup stops written, handshake result).
    fn old_first_then_after(
        old: BoardState,
        after: Option<BoardState>,
    ) -> (usize, Result<StatusSnapshot, String>) {
        use std::sync::Arc;
        use std::sync::atomic::AtomicUsize;

        let mut cfg = serial([0; AXES]);
        let crc = cfg.expected_crc();
        let pty = crate::serial_port::TestPty::open();
        let (master, path) = (pty.master, pty.path.clone());
        let port = PortFd::open(&path, None).expect("open the pty");
        let stops = Arc::new(AtomicUsize::new(0));
        let done = Arc::new(AtomicBool::new(false));
        let fake = {
            let (stops, done) = (Arc::clone(&stops), Arc::clone(&done));
            std::thread::spawn(move || {
                let put = |msg: &WireMsg| {
                    let b = encode(msg).expect("encode");
                    // SAFETY: write to the open master fd from a valid buffer.
                    let n = unsafe { libc::write(master, b.as_ptr().cast(), b.len()) };
                    assert_eq!(n, b.len() as isize, "write to the pty");
                };
                let status = |seq: u16, state: BoardState| {
                    let mut s = board(state, DriveState::On, crc);
                    s.seq = seq;
                    if state == BoardState::Off {
                        s.status.drives = [DriveState::Off; AXES];
                    }
                    WireMsg::Status(s)
                };
                put(&status(1, old));
                let mut dec = Decoder::new();
                let mut buf = [0u8; 512];
                let (mut seq, mut heard) = (10u16, false);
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
                        match msg {
                            WireMsg::Mpwr(q) => {
                                heard = true;
                                let answer = |seq: u16| {
                                    WireMsg::MpwrState(MpwrState {
                                        seq,
                                        on: true,
                                        ms: 0,
                                        dwell_ms: 0,
                                    })
                                };
                                // An earlier connection's answer and one more old STATUS come first, each in its own read.
                                for m in [answer(q.seq ^ 1), status(2, old)] {
                                    put(&m);
                                    std::thread::sleep(std::time::Duration::from_millis(30));
                                }
                                put(&answer(q.seq));
                            }
                            WireMsg::Power(p) if p.action == PowerAction::Stop => {
                                stops.fetch_add(1, Ordering::Relaxed);
                                put(&WireMsg::Reply(Reply {
                                    seq: p.seq,
                                    ok: true,
                                    text: String::new(),
                                }));
                            }
                            _ => {}
                        }
                    }
                    if heard && let Some(state) = after {
                        seq = seq.wrapping_add(1);
                        put(&status(
                            seq,
                            if stops.load(Ordering::Relaxed) > 0 {
                                BoardState::Stopped
                            } else {
                                state
                            },
                        ));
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
        fake.join().expect("the fake board");
        drop(port);
        pty.close();
        (stops.load(Ordering::Relaxed), got.map(|(snap, _)| snap))
    }

    /// #2081: the handshake judges the board only by a STATUS decoded after the answer to its own connect probe. An old Off frame
    /// first, then the probe's answer, then On: the startup Stop must be written. The other way round (old On, then Stopped): none.
    /// A board that sends no STATUS after the answer ends in the handshake timeout.
    #[test]
    fn the_handshake_judges_the_board_only_after_the_answer_to_its_own_probe() {
        let (stops, got) = old_first_then_after(BoardState::Off, Some(BoardState::On));
        assert_eq!(
            stops, 1,
            "the board is On after the probe's answer: the startup stop must be written once"
        );
        assert_eq!(got.expect("the handshake").board_state, BoardState::Stopped);
        let (stops, got) = old_first_then_after(BoardState::On, Some(BoardState::Stopped));
        assert_eq!(
            stops, 0,
            "the board is Stopped after the probe's answer: no startup stop"
        );
        assert_eq!(got.expect("the handshake").board_state, BoardState::Stopped);
        let (_, got) = old_first_then_after(BoardState::Off, None);
        assert_eq!(
            got.expect_err("no STATUS after the probe's answer"),
            "no matching STATUS received before handshake timeout"
        );
    }

    /// #1565: a board whose first STATUS carries another firmware than the expected one is refused at connect, before any CONFIG is written.
    /// The incident's pair: the board reported 0x9902286B, the calibration's meta.fw was 0xA4D43B18.
    #[test]
    fn a_connect_to_another_firmware_is_refused_before_any_config() {
        use std::sync::Arc;
        const PROBE: u16 = 0x5a5a;
        let mut cfg = serial([0; AXES]);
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
        let mut cfg = serial([0; AXES]);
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
                    s.status.drives = [DriveState::Off; AXES];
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
}
