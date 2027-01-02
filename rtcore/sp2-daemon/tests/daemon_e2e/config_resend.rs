use rtcore::AXES;
use rtcore::ZERO_POSE;
use rtcore::wire::*;
use rtdaemon::os_rt::HubClass;
use rtdaemon::protocol::*;
use rtdaemon::rawlog::SEGMENT_BYTES;
use rtdaemon::serial_io::SerialConfig;
use rtdaemon::{DaemonOptions, run_daemon};
use std::fs;
use std::os::fd::RawFd;
use std::os::unix::net::UnixStream;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::{Duration, Instant};

use super::harness::*;

/// What a steady-CONFIG test sets while its board runs (#1278). `reset` makes the board lose its config: it reports cfg 0 and never
/// adopts a CONFIG. `lag` makes its status stream stale. `configs` records each CONFIG that reaches the board after `reset`, with the
/// reference it names (#1513).
#[derive(Default)]
struct BoardKnobs {
    stop: AtomicBool,
    reset: AtomicBool,
    lag: AtomicBool,
    configs: Mutex<Vec<SentConfig>>,
}

/// A CONFIG the board read: (seq, when, its q_ref).
type SentConfig = (u16, Instant, Option<[Option<f32>; AXES]>);

impl BoardKnobs {
    /// Counts a CONFIG only once the board is reset. The handshake's CONFIG is sent before `reset` is set, so it is not counted.
    fn record_config(&self, seq: u16, q_ref: Option<[Option<f32>; AXES]>) {
        if self.reset.load(Ordering::Relaxed) {
            self.configs
                .lock()
                .unwrap()
                .push((seq, Instant::now(), q_ref));
        }
    }

    fn sent(&self) -> Vec<SentConfig> {
        self.configs.lock().unwrap().clone()
    }
}

/// A G474 stand-in that adopts the CONFIG the handshake gives it, then loses it on `reset`. Every CONFIG is answered ok.
fn spawn_board_that_loses_its_config(
    master_fd: RawFd,
    q: [f64; AXES],
    want_crc: u32,
    knobs: Arc<BoardKnobs>,
) -> thread::JoinHandle<()> {
    thread::spawn(move || {
        let origin = Instant::now();
        let mut dec = Decoder::new();
        let mut seq: u16 = 0;
        let mut ack: u16 = 0;
        let mut stamp = 0.0;
        let mut buf = [0u8; 2048];
        while !knobs.stop.load(Ordering::Relaxed) {
            let n = unsafe { libc::read(master_fd, buf.as_mut_ptr().cast(), buf.len()) };
            if n > 0 {
                for msg in dec.feed(&buf[..n as usize]) {
                    if let Some(a) = probe_answer(&msg) {
                        unsafe {
                            libc::write(master_fd, a.as_ptr().cast(), a.len());
                        }
                    }
                    let reply = match msg {
                        WireMsg::Power(p) => {
                            ack = p.seq;
                            Reply {
                                seq: p.seq,
                                ok: true,
                                text: String::new(),
                            }
                        }
                        WireMsg::Config(c) => {
                            knobs.record_config(c.seq, c.q_ref);
                            Reply {
                                seq: c.seq,
                                ok: true,
                                text: String::new(),
                            }
                        }
                        _ => continue,
                    };
                    let rep = encode(&WireMsg::Reply(reply)).unwrap();
                    unsafe {
                        libc::write(master_fd, rep.as_ptr().cast(), rep.len());
                    }
                }
            }
            // The device stamp keeps up with the wall clock until the test lags it, then advances far more slowly.
            if knobs.lag.load(Ordering::Relaxed) {
                stamp += 0.000_001;
            } else {
                stamp = origin.elapsed().as_secs_f64();
            }
            let cfg = if knobs.reset.load(Ordering::Relaxed) {
                0
            } else {
                want_crc
            };
            seq = seq.wrapping_add(1);
            let st = encode(&WireMsg::Status(StatusMsg {
                seq,
                status: Status {
                    t: [stamp; AXES],
                    q,
                    state: BoardState::Off,
                    drives: [DriveState::Off; AXES],
                    fault: None,
                    clearable: false,
                    now: stamp,
                    off: 0.0,
                    back_mask: None,
                },
                fw: 0xDEAD_BEEF,
                cfg,
                tgt: 0,
                ack,
                qok: QOK_ALL,
            }))
            .unwrap();
            unsafe {
                libc::write(master_fd, st.as_ptr().cast(), st.len());
            }
            thread::sleep(Duration::from_millis(2));
        }
        unsafe {
            libc::close(master_fd);
        }
    })
}

/// A daemon on a board that loses its config on `reset` (`spawn_board_that_loses_its_config`), and its client, linked.
struct SteadyRig {
    stream: UnixStream,
    knobs: Arc<BoardKnobs>,
    daemon_shutdown: Arc<AtomicBool>,
    daemon_handle: thread::JoinHandle<()>,
    board_handle: thread::JoinHandle<()>,
    sock_path: std::path::PathBuf,
}

impl SteadyRig {
    /// The board reads `q`; the daemon's spawn config names `q_ref`.
    fn start(name: &str, q: [f64; AXES], q_ref: Option<[Option<f32>; AXES]>) -> Self {
        let ik = symmetric_ik();
        let (master_fd, slave_path) = open_pty();
        let sock_path =
            std::env::temp_dir().join(format!("sp2-e2e-{name}-{}.sock", std::process::id()));
        let _ = fs::remove_file(&sock_path);
        let serial_cfg = SerialConfig {
            device: slave_path,
            expected_fw: Some(0xDEAD_BEEF),
            addr: [1, 2, 3, 4, 5, 6],
            sign: [1, 1, 1, 1, 1, 1],
            turns: [0; AXES],
            current: [CURRENT_DEFAULT; AXES],
            q_ref,
            adoptable: Vec::new(),
            link_timeout_s: 0.2,
        };
        let want_crc = serial_cfg.expected_crc();
        let knobs = Arc::new(BoardKnobs::default());
        let board_handle =
            spawn_board_that_loses_its_config(master_fd, q, want_crc, Arc::clone(&knobs));
        let daemon_shutdown = Arc::new(AtomicBool::new(false));
        let d_sh = Arc::clone(&daemon_shutdown);
        let d_sock = sock_path.clone();
        let raw_base = raw_base_in();
        let (result_tx, result_rx) = std::sync::mpsc::channel();
        let daemon_handle = thread::spawn(move || {
            let res = run_daemon(
                DaemonOptions {
                    sock_path: d_sock,
                    serial: serial_cfg,
                    ik,
                    lash: None,
                    rate_hz: 400.0,
                    clock: None,
                    raw_base,
                    raw_segment_bytes: SEGMENT_BYTES,
                    hub: HubClass::Default,
                    limits: None,
                },
                d_sh,
            );
            let _ = result_tx.send(res);
        });
        let client = try_connect_until(&sock_path, CONNECT_BUDGET);
        let daemon_result = result_rx.try_recv();
        assert!(
            client.is_some(),
            "connect to sp2-daemon unix socket; daemon result: {daemon_result:?}"
        );
        let mut stream = client.unwrap();
        stream
            .set_read_timeout(Some(Duration::from_secs(2)))
            .unwrap();
        assert!(
            await_link_up(&mut stream, Duration::from_secs(3)),
            "the link did not come up"
        );
        Self {
            stream,
            knobs,
            daemon_shutdown,
            daemon_handle,
            board_handle,
            sock_path,
        }
    }

    /// The daemon's answer to `cmd`, whose id is `id`: (ok, text).
    fn rpc(&mut self, id: u64, cmd: &IpcCommand) -> (bool, String) {
        let json = serde_json::to_vec(cmd).unwrap();
        write_ipc_frame(&mut self.stream, KIND_JSON_CMD, &json).unwrap();
        let got = await_event(
            &mut self.stream,
            |e| matches!(e, IpcEvent::Reply { id: got, .. } if *got == id),
            Duration::from_secs(2),
        );
        let Some(IpcEvent::Reply { ok, text, .. }) = got else {
            unreachable!("no reply to {id}: {got:?}");
        };
        (ok, text)
    }

    fn finish(self) {
        drop(self.stream);
        self.daemon_shutdown.store(true, Ordering::Release);
        self.knobs.stop.store(true, Ordering::Release);
        self.daemon_handle.join().unwrap();
        self.board_handle.join().unwrap();
        let _ = fs::remove_file(&self.sock_path);
    }
}

/// The steady CONFIG (#1278). A board that has lost its config is sent one about every CONFIG_RESEND_S (0.2 s), and each one is
/// acked (config_reply ok). With `stale`, the status stream lags too: its statuses carry qok 0, and the resend must still go out.
fn the_steady_config_is_resent_about_every_0_2_s(stale: bool) {
    let _turn = daemon_turn();
    let q0 = symmetric_ik().solve(&ZERO_POSE, None, None).unwrap();
    let name = if stale { "steady-stale" } else { "steady" };
    let mut rig = SteadyRig::start(name, q0, None);

    // From here every status says cfg 0, so the steady supervision has to resend the CONFIG on its own.
    rig.knobs.reset.store(true, Ordering::Relaxed);
    if stale {
        rig.knobs.lag.store(true, Ordering::Relaxed);
    }
    let deadline = Instant::now() + Duration::from_millis(2500);
    let mut acks: Vec<(u16, bool)> = Vec::new();
    let mut saw_stale = false;
    while Instant::now() < deadline {
        if let Ok((kind, payload)) = read_ipc_frame(&mut rig.stream) {
            match kind {
                KIND_JSON_EVENT => {
                    if let IpcEvent::ConfigReply { seq, ok, .. } =
                        serde_json::from_slice::<IpcEvent>(&payload).unwrap()
                    {
                        acks.push((seq, ok));
                    }
                }
                KIND_BIN_TELEMETRY => {
                    let snap = TelemetrySnapshot::from_bytes(&payload).unwrap();
                    // qok 0 while linked (flags bit 0 is link_up): a stale status was published to the host.
                    saw_stale |= snap.flags & 1 != 0 && snap.qok == 0;
                }
                _ => {}
            }
        }
    }

    let sent = rig.knobs.sent();
    let slowest_gap = sent
        .windows(2)
        .map(|w| (w[1].1 - w[0].1).as_secs_f64())
        .fold(0.0_f64, f64::max);
    assert!(
        (7..=16).contains(&sent.len()),
        "{} steady CONFIGs in 2.5 s; expected one about every 0.2 s (7 to 16)",
        sent.len()
    );
    assert!(
        slowest_gap <= 0.6,
        "a steady CONFIG came {slowest_gap:.3} s after the one before; expected about 0.2 s"
    );
    assert!(
        acks.iter().all(|&(_, ok)| ok) && acks.len() + 1 >= sent.len(),
        "config_reply events {acks:?} for {} CONFIGs: each must be acked ok",
        sent.len()
    );
    if stale {
        assert!(
            saw_stale,
            "the status stream never went stale (no qok 0 telemetry)"
        );
    }
    rig.finish();
}

#[test]
fn a_steady_config_is_resent_about_every_0_2_s_and_each_is_acked() {
    the_steady_config_is_resent_about_every_0_2_s(false);
}

#[test]
fn a_steady_config_is_still_resent_while_the_status_stream_is_stale() {
    the_steady_config_is_resent_about_every_0_2_s(true);
}

/// #1513: a CONFIG the daemon resends to a board that lost its config (a G474 reboot) names the reference the host last sent (`q_ref`),
/// not the one the daemon was spawned with and not the board's own reads. After a rezero the spawn's reference is a whole turn off; after
/// a relabel the reads are, and the board picks each leg's whole turn nearest the reference (firmware fw_turn.c). A reference the CONFIG
/// cannot carry is refused and the last good one kept.
#[test]
fn a_resent_config_names_the_reference_the_host_last_sent_never_the_reads() {
    let _turn = daemon_turn();
    let q0 = symmetric_ik().solve(&ZERO_POSE, None, None).unwrap();
    let spawn = [Some(0.05_f32); AXES];
    let host: [Option<f32>; AXES] = [
        Some(0.3),
        Some(-0.3),
        None,
        Some(0.2),
        Some(-0.2),
        Some(0.1),
    ];
    for (r, h) in q0.iter().zip(host.iter().flatten()) {
        assert!(
            (f64::from(*h) - r).abs() > 0.05,
            "a read {r} too near the host's {h} to tell them apart"
        );
    }
    let mut rig = SteadyRig::start("qref", q0, Some(spawn));
    let set = |id, q_ref| IpcCommand::QRef { id, q_ref };
    assert_eq!(
        rig.rpc(41, &set(41, host)),
        (true, "q_ref: 5 leg(s)".to_string())
    );
    let (ok, text) = rig.rpc(42, &set(42, [Some(100.0); AXES]));
    assert!(
        !ok && text.starts_with("q_ref: each entry null or finite"),
        "{ok} {text}"
    );

    rig.knobs.reset.store(true, Ordering::Relaxed);
    let _ = events_for(&mut rig.stream, Duration::from_millis(700));
    let sent = rig.knobs.sent();
    assert!(
        !sent.is_empty(),
        "the board that lost its config was sent no CONFIG"
    );
    for (seq, _, q_ref) in &sent {
        assert_eq!(
            *q_ref,
            Some(host),
            "CONFIG {seq} named {q_ref:?}, not the host's reference"
        );
    }
    rig.finish();
}
