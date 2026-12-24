use std::os::fd::RawFd;
use std::sync::atomic::{AtomicBool, AtomicUsize, Ordering};
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::{Duration, Instant};

use sp2_core::LEGS;
use sp2_core::wire::*;

use super::ClockFile;

/// What the status board saw of the daemon's end, in order (#1393).
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(crate) enum Saw {
    /// a POWER stop (the brake-and-hold the daemon writes on a loss or a shutdown)
    Stop,
    /// the port let go: the pty's slave closed by its last holder, the daemon
    Released,
}

/// A G474 stand-in for the binary's pty: streams STATUS in `state` (its drives on iff On), answers POWER, and counts the TARGETs it
/// reads (`targets`). Its clock is its own wall, or the link time of `clock` when the daemon is given one (an emulator's board). While
/// `quiet` is Some, it sends HEALTH every 10th STATUS with that host-quiet flag (1: the board holds after a host silence, so the daemon
/// writes no TARGET until it is 0). `extra` goes before each STATUS, in the same write: frames a test wants on the link.
#[allow(clippy::too_many_arguments)]
pub(crate) fn spawn_status_board(
    master_fd: RawFd,
    q: [f64; LEGS],
    want_crc: u32,
    stop: Arc<AtomicBool>,
    state: Arc<Mutex<BoardState>>,
    targets: Arc<AtomicUsize>,
    clock: Option<ClockFile>,
    quiet: Arc<Mutex<Option<u8>>>,
    saw: Arc<Mutex<Vec<Saw>>>,
    extra: Vec<u8>,
) -> thread::JoinHandle<()> {
    thread::spawn(move || {
        let origin = Instant::now();
        let mut dec = Decoder::new();
        let mut seq: u16 = 0;
        let mut ack: u16 = 0;
        let mut buf = [0u8; 2048];
        let mut linked = false; // (a read before the daemon opened the slave is no release)
        while !stop.load(Ordering::Relaxed) {
            let n = unsafe { libc::read(master_fd, buf.as_mut_ptr().cast(), buf.len()) };
            let hung_up = n == 0
                || (n < 0 && std::io::Error::last_os_error().raw_os_error() == Some(libc::EIO));
            if linked && hung_up {
                let mut saw = saw.lock().unwrap();
                if saw.last() != Some(&Saw::Released) {
                    saw.push(Saw::Released);
                }
            }
            if n > 0 {
                linked = true;
                for msg in dec.feed(&buf[..n as usize]) {
                    if let Some(a) = probe_answer(&msg) {
                        unsafe {
                            libc::write(master_fd, a.as_ptr().cast(), a.len());
                        }
                    }
                    if let WireMsg::Target(_) = msg {
                        targets.fetch_add(1, Ordering::Relaxed);
                    }
                    if let WireMsg::Power(p) = msg {
                        if p.action == PowerAction::Stop {
                            saw.lock().unwrap().push(Saw::Stop);
                        }
                        ack = p.seq;
                        let rep = encode(&WireMsg::Reply(Reply {
                            seq: p.seq,
                            ok: true,
                            text: String::new(),
                        }))
                        .unwrap();
                        unsafe {
                            libc::write(master_fd, rep.as_ptr().cast(), rep.len());
                        }
                    }
                }
            }
            seq = seq.wrapping_add(1);
            let stamp = clock
                .as_ref()
                .map_or_else(|| origin.elapsed().as_secs_f64(), ClockFile::now);
            let now_state = *state.lock().unwrap();
            let drive = if now_state == BoardState::On {
                DriveState::On
            } else {
                DriveState::Off
            };
            let st = encode(&WireMsg::Status(StatusMsg {
                seq,
                status: Status {
                    t: [stamp; LEGS],
                    q,
                    state: now_state,
                    drives: [drive; LEGS],
                    fault: None,
                    clearable: false,
                    now: stamp,
                    off: 0.0,
                    back_mask: None,
                },
                fw: 0xDEAD_BEEF,
                cfg: want_crc,
                tgt: 0,
                ack,
                qok: QOK_ALL,
            }))
            .unwrap();
            let st = [extra.as_slice(), st.as_slice()].concat();
            unsafe {
                libc::write(master_fd, st.as_ptr().cast(), st.len());
            }
            if let Some(q) = *quiet.lock().unwrap()
                && seq.is_multiple_of(10)
            {
                let h = encode(&WireMsg::Health(Box::new(quiet_health(seq, q)))).unwrap();
                unsafe {
                    libc::write(master_fd, h.as_ptr().cast(), h.len());
                }
            }
            thread::sleep(Duration::from_millis(2));
        }
        unsafe {
            libc::close(master_fd);
        }
    })
}

/// A HEALTH frame whose only news is the host-quiet flag `quiet_now` (its hold begun at 1; the fields before it zero, the motor supply on).
pub(crate) fn quiet_health(seq: u16, quiet_now: u8) -> HealthMsg {
    HealthMsg {
        seq,
        f5_deferred: 0,
        f5_clipped: 0,
        stray: 0,
        bad_crc: 0,
        tx_refused: 0,
        tec: [0; 2],
        rec: [0; 2],
        asks: [0; LEGS],
        misses: [0; LEGS],
        skips: [0; LEGS],
        slips: [0; LEGS],
        giveups: [0; LEGS],
        // (the tail is cumulative: the quiet field is on the wire only after every one before it)
        reset: Some(0),
        up_ms: Some(0),
        turns: Some([0; LEGS]),
        turns_crc: Some(0),
        aux: Some([0; 7]),
        fan: Some(FanState {
            seq: 0,
            level: 0,
            pm: 0,
            duty: 0,
            kick: false,
        }),
        mpwr: Some(MpwrState {
            seq: 0,
            on: true,
            ms: 0,
            dwell_ms: 0,
        }),
        ambiguous: Some([None; LEGS]),
        down: Some([0; 4]),
        quiet: Some((1, quiet_now, 0)),
        tgt: None,
    }
}

/// Writes what the pty accepts now, and keeps exactly those bytes.
/// A fake board's answer to the daemon's connect probe (MPWR_QUERY, max-physical-lab/stewart-platform-2-0#1484): the supply is on.
pub(crate) fn probe_answer(msg: &WireMsg) -> Option<Vec<u8>> {
    match msg {
        WireMsg::Mpwr(m) => Some(
            encode(&WireMsg::MpwrState(MpwrState {
                seq: m.seq,
                on: true,
                ms: 0,
                dwell_ms: 0,
            }))
            .unwrap(),
        ),
        _ => None,
    }
}

/// What a finite recording board has done so far, for a test that waits until the daemon has drained the board's whole
/// stream (#1688): the bytes written to the pty, and whether the stream is over. `linked` is the test's word to the board that its
/// client has seen the link up: the finite count starts there, so a client that comes late still finds the board streaming.
#[derive(Clone, Default)]
pub(crate) struct BoardMark {
    pub(crate) written: Arc<AtomicUsize>,
    pub(crate) finished: Arc<AtomicBool>,
    pub(crate) linked: Arc<AtomicBool>,
}

/// The fake board of the raw-log tests: answers POWER, streams STATUS, and keeps the bytes it wrote and the bytes it read.
/// `status_frames`: it streams that many STATUS frames, from `mark.linked` when there is a mark, and then only answers (a finite stream
/// a test can wait out and compare whole); `None`: it streams until stopped. `mark`: the board's progress, when a test waits on it.
pub(crate) fn spawn_recording_board(
    master_fd: RawFd,
    q: [f64; LEGS],
    want_crc: u32,
    stop: Arc<AtomicBool>,
    status_frames: Option<usize>,
    mark: Option<BoardMark>,
) -> thread::JoinHandle<(Vec<u8>, Vec<u8>)> {
    thread::spawn(move || {
        let origin = Instant::now();
        let mut dec = Decoder::new();
        let mut seq: u16 = 0;
        let mut ack: u16 = 0;
        let mut buf = [0u8; 2048];
        let mut written = Vec::new();
        let mut received = Vec::new();
        let mut frames = 0usize;
        while !stop.load(Ordering::Relaxed) {
            let n = unsafe { libc::read(master_fd, buf.as_mut_ptr().cast(), buf.len()) };
            if n > 0 {
                received.extend_from_slice(&buf[..n as usize]);
                for msg in dec.feed(&buf[..n as usize]) {
                    if let Some(a) = probe_answer(&msg) {
                        write_board(master_fd, &a, &mut written, mark.as_ref());
                    }
                    // A finite board is silent once its stream is over: the daemon's Stop at shutdown is not answered, so what the
                    // board wrote is exactly the stream a test compares with the log.
                    if let WireMsg::Power(p) = msg
                        && status_frames.is_none_or(|n| frames < n)
                    {
                        ack = p.seq;
                        let rep = encode(&WireMsg::Reply(Reply {
                            seq: p.seq,
                            ok: true,
                            text: String::new(),
                        }))
                        .unwrap();
                        write_board(master_fd, &rep, &mut written, mark.as_ref());
                    }
                }
            }
            if status_frames.is_some_and(|n| frames >= n) {
                thread::sleep(Duration::from_millis(2));
                continue;
            }
            if mark
                .as_ref()
                .is_none_or(|m| m.linked.load(Ordering::Relaxed))
            {
                frames += 1;
            }
            seq = seq.wrapping_add(1);
            let stamp = origin.elapsed().as_secs_f64();
            let st = encode(&WireMsg::Status(StatusMsg {
                seq,
                status: Status {
                    t: [stamp; LEGS],
                    q,
                    state: BoardState::Off,
                    drives: [DriveState::Off; LEGS],
                    fault: None,
                    clearable: false,
                    now: stamp,
                    off: 0.0,
                    back_mask: None,
                },
                fw: 0xDEAD_BEEF,
                cfg: want_crc,
                tgt: 0,
                ack,
                qok: QOK_ALL,
            }))
            .unwrap();
            write_board(master_fd, &st, &mut written, mark.as_ref());
            // The stream is over: every byte the board will write from its stream is in the pty.
            if status_frames == Some(frames)
                && let Some(m) = &mark
            {
                m.finished.store(true, Ordering::Relaxed);
            }
            thread::sleep(Duration::from_millis(2));
        }
        unsafe {
            libc::close(master_fd);
        }
        (written, received)
    })
}

/// Writes what the pty accepts now, and keeps exactly those bytes.
pub(crate) fn write_board(
    master_fd: RawFd,
    bytes: &[u8],
    written: &mut Vec<u8>,
    mark: Option<&BoardMark>,
) {
    let n = unsafe { libc::write(master_fd, bytes.as_ptr().cast(), bytes.len()) };
    if n > 0 {
        written.extend_from_slice(&bytes[..n as usize]);
        if let Some(m) = mark {
            m.written.store(written.len(), Ordering::Relaxed);
        }
    }
}
