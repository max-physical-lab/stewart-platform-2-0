//! Library entry point for `sp2-daemon` so both `main.rs` and end-to-end
//! integration tests run the exact same three-thread real-time daemon.

// A bare `eprint!`/`eprintln!` panics when stderr is gone (EPIPE once the hub that read it died), and the thread it kills may be the one
// ending the daemon: every diagnostic goes through `diag::warn` (#1356, #1393, #1523).
#![deny(clippy::print_stderr)]
// The same for stdout (#1524): the hub's stdout is the daemon's (host/rtclient/conn.py), so a `print!`/`println!` at run time panics
// the same way once that pipe has no reader.
#![deny(clippy::print_stdout)]

pub mod client_out;
pub mod diag;
pub mod event_tx;
pub mod health_ring;
#[cfg(machine = "stewart")]
pub mod imu_range;
pub mod ipc;
pub mod link_clock;
pub mod link_stats;
pub mod link_watch;
pub mod machine;
pub mod os_rt;
pub mod process_usage;
pub mod protocol;
pub mod rawlog;
pub mod reader_history;
pub mod rig;
pub mod rt_loop;
pub mod serial_handshake;
pub mod serial_io;
pub mod serial_port;
pub mod stop_owed;

use std::io;
use std::path::{Path, PathBuf};
use std::sync::Arc;
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::thread;
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

use rtrb::RingBuffer;
use sp2_core::engine::{ControlEngine, MAX_TRAJ_SAMPLES};
use sp2_core::machine::Kinematics;
#[cfg(machine = "stewart")]
use sp2_core::machine::stewart::kin::LashIK;

use crate::diag::warn;
use crate::event_tx::EventTx;
use crate::health_ring::{DropOldestRing, HEALTH_SLOTS};
use crate::ipc::{IpcChannels, Upload, run_ipc_thread};
use crate::link_clock::{Floor, LinkClock, LinkTime, monotonic_s};
use crate::os_rt::HubClass;
use crate::rawlog::{AnchorLog, QUEUE_BYTES, RawAnchor, RawLog, RawLogConfig};
use crate::rt_loop::{RtChannels, run_rt_thread};
use crate::serial_io::{RawWire, SerialChannels, SerialConfig, run_serial_thread};

/// How long the daemon waits for the raw log's writer to finish its queue once the link has stopped.
const RAW_LOG_JOIN: Duration = Duration::from_secs(10);

pub struct DaemonOptions {
    pub sock_path: PathBuf,
    pub serial: SerialConfig,
    pub ik: Kinematics,
    #[cfg(machine = "stewart")]
    pub lash: Option<LashIK>,
    pub rate_hz: f64,
    /// The host's shared link clock file: the plant time the status freshness is judged on (`link_clock.rs`). None: the
    /// daemon's own wall clock, which is the real machine's link time (no emulator publishes a progress record).
    pub clock: Option<PathBuf>,
    /// The raw link log's base (`<log>.raw`): segments `<base>.<n>` are written while the daemon runs. None: no raw log.
    pub raw_base: Option<PathBuf>,
    /// Bytes at which a raw log segment rotates (`rawlog::SEGMENT_BYTES` in a run; tests make it small to rotate).
    pub raw_segment_bytes: u64,
    pub hub: HubClass,
}

/// The daemon's link time over the host's clock file, or over the wall clock when there is none. Each thread holds its own
/// `LinkTime` (its own last values), all on the one `floor` of the process.
fn open_link_time(origin: Instant, clock: Option<&Path>, floor: &Floor) -> io::Result<LinkTime> {
    let clock = clock
        .map(|path| LinkClock::open_sharing(path, floor))
        .transpose()?;
    Ok(LinkTime::new(origin, clock))
}

/// Opens the raw log under `base` (`<log>.raw`), so the link's bytes are recorded from the first byte on. Segment 0 opens here
/// and every segment after it, with its anchor added to `anchors`. A log that cannot be opened is an error: the daemon does not
/// run without the record it was asked to keep (rule 13).
fn start_raw_log(
    base: &Path,
    segment_bytes: u64,
    origin: Instant,
    clock: Option<&Path>,
    floor: &Floor,
    anchors: &Arc<AnchorLog>,
) -> io::Result<(RawWire, RawLog)> {
    let mut tap_link = open_link_time(origin, clock, floor)?;
    let mut anchor_link = open_link_time(origin, clock, floor)?;
    let anchors = Arc::clone(anchors);
    let opened = Box::new(move |segment: u64| {
        let (t, scale) = anchor_link.now_and_scale();
        let wall = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .map_or(f64::NAN, |d| d.as_secs_f64());
        let anchor = RawAnchor {
            segment,
            t,
            wall,
            mono: monotonic_s(),
            scale,
        };
        anchors.push(anchor);
    });
    let cfg = RawLogConfig {
        base: base.to_path_buf(),
        first_segment: 0,
        segment_bytes,
        queue_bytes: QUEUE_BYTES,
        now: Box::new(move || tap_link.now()),
    };
    let (tap, log) = RawLog::start(cfg, opened)?;
    let stats = log.counters();
    Ok((RawWire { tap, stats }, log))
}

/// Start all three threads and block until `shutdown` is set (via IPC `Shutdown` or signal).
pub fn run_daemon(opts: DaemonOptions, shutdown: Arc<AtomicBool>) -> io::Result<()> {
    let origin = Instant::now();
    let estop = Arc::new(AtomicU64::new(0)); // the cause of a stop raised by the IPC thread (stop_owed::StopCause), 0 for none
    let power_stop_pending = Arc::new(AtomicU64::new(0)); // the cause of a stop the rt tick decided, not yet written
    let floor = Floor::default();
    let link = open_link_time(origin, opts.clock.as_deref(), &floor)?;
    let rt_link = open_link_time(origin, opts.clock.as_deref(), &floor)?;
    let raw_anchors = Arc::new(AnchorLog::default());
    let raw = opts
        .raw_base
        .as_deref()
        .map(|base| {
            start_raw_log(
                base,
                opts.raw_segment_bytes,
                origin,
                opts.clock.as_deref(),
                &floor,
                &raw_anchors,
            )
        })
        .transpose()?;
    let (raw_wire, raw_log) = raw.unzip();
    let ipc_link = open_link_time(origin, opts.clock.as_deref(), &floor)?;

    let (ser_to_rt_tx, ser_to_rt_rx) = RingBuffer::new(256);
    #[cfg(machine = "stewart")]
    let (imu_tx, imu_rx) = RingBuffer::new(256);
    let (rt_to_ser_tx, rt_to_ser_rx) = RingBuffer::new(256);
    let (ipc_to_ser_tx, ipc_to_ser_rx) = RingBuffer::new(64);
    let (cmd_tx, cmd_rx) = RingBuffer::new(256);
    let (traj_tx, traj_rx) = RingBuffer::new(4);
    let (traj_recycle_tx, traj_recycle_rx) = RingBuffer::new(8);
    let (telem_tx, telem_rx) = RingBuffer::new(64);
    let (tape_tx, tape_rx) = RingBuffer::new(2048);
    let tape_dropped = Arc::new(AtomicU64::new(0));
    let telem_dropped = Arc::new(AtomicU64::new(0));
    let tube_overflow = Arc::new(AtomicU64::new(0));
    let link_stats = Arc::new(link_stats::LinkStats::default());
    let link_stats_rt = Arc::clone(&link_stats);
    let tape_dropped_rt = Arc::clone(&tape_dropped);
    let telem_dropped_rt = Arc::clone(&telem_dropped);
    let tube_overflow_rt = Arc::clone(&tube_overflow);
    let (ev_ser_tx, ev_ser_rx) = RingBuffer::new(128);
    let (ev_rt_tx, ev_rt_rx) = RingBuffer::new(128);
    let (watch_tx, watch_rx) = RingBuffer::new(64);
    // Every event the serial thread, the rt thread or the link watch could not queue: the IPC thread tells the client the total (#1458).
    let events_refused = Arc::new(AtomicU64::new(0));
    let watch_tx = EventTx::new(watch_tx, Arc::clone(&events_refused));
    let events_refused_ser = Arc::clone(&events_refused);
    let events_refused_rt = Arc::clone(&events_refused);
    // 10 Hz HEALTH frames (6.4 s at a stalled consumer); kept off ev_ser so they cannot evict BoardFault. A full ring drops its OLDEST frame
    // and counts it (health_ring.rs), so the newest frame, with the G474's latest latched ambiguity, is never the one lost; each frame it keeps
    // carries its receipt (protocol.rs HealthEvent::rx_s), so a backlog reads old at the host (#1420).
    let health = Arc::new(DropOldestRing::new(HEALTH_SLOTS, Arc::default()));
    let health_ser = Arc::clone(&health);
    let (beat, beat_stream) = reader_history::channel(Arc::clone(&events_refused));
    let (target, target_stream) = reader_history::channel(Arc::clone(&events_refused));
    #[cfg(machine = "stewart")]
    let engine = ControlEngine::new(opts.ik, opts.lash, opts.rate_hz, MAX_TRAJ_SAMPLES);
    #[cfg(machine = "gimbal")]
    let engine = ControlEngine::new(opts.ik, opts.rate_hz, MAX_TRAJ_SAMPLES);

    // Started before the IPC thread: a daemon that answers a ping has its link watch running, which the host logs as the session's
    // `stall_watch` (host/rtclient/daemonmachine.py open, host/analysis/linkstall.py).
    let watch_handle = link_watch::spawn(
        opts.hub,
        origin,
        open_link_time(origin, opts.clock.as_deref(), &floor)?,
        beat_stream,
        target_stream,
        Arc::clone(&shutdown),
        watch_tx,
    )?;
    let sh_ser = Arc::clone(&shutdown);
    let psp_ser = Arc::clone(&power_stop_pending);
    let ser_handle = thread::Builder::new()
        .name("serial-io".to_string())
        .spawn(move || {
            run_serial_thread(
                opts.serial,
                origin,
                sh_ser,
                psp_ser,
                SerialChannels {
                    turned: Default::default(),
                    rt_rx: rt_to_ser_rx,
                    ipc_rx: ipc_to_ser_rx,
                    rt_tx: EventTx::new(ser_to_rt_tx, Arc::clone(&events_refused_ser)),
                    #[cfg(machine = "stewart")]
                    imu_tx: EventTx::new(imu_tx, Arc::clone(&events_refused_ser)),
                    event_tx: EventTx::new(ev_ser_tx, events_refused_ser),
                    health_tx: health_ser,
                    beat,
                    target: reader_history::TargetBeat::new(target),
                    raw: raw_wire,
                    stats: link_stats,
                },
                link,
            );
        })?;

    let sh_rt = Arc::clone(&shutdown);
    let es_rt = Arc::clone(&estop);
    let psp_rt = Arc::clone(&power_stop_pending);
    let rt_handle = match thread::Builder::new()
        .name("rt-tick".to_string())
        .spawn(move || {
            run_rt_thread(
                engine,
                rt_link,
                sh_rt,
                es_rt,
                psp_rt,
                RtChannels {
                    serial_rx: ser_to_rt_rx,
                    #[cfg(machine = "stewart")]
                    imu_rx,
                    serial_tx: EventTx::new(rt_to_ser_tx, Arc::clone(&events_refused_rt)),
                    cmd_rx,
                    traj_rx,
                    traj_recycle_tx,
                    telem_tx,
                    tape_tx,
                    tape_dropped: tape_dropped_rt,
                    telem_dropped: telem_dropped_rt,
                    tube_overflow: tube_overflow_rt,
                    link_stats: link_stats_rt,
                    event_tx: EventTx::new(ev_rt_tx, events_refused_rt),
                },
            );
        }) {
        Ok(h) => h,
        Err(e) => {
            shutdown.store(true, Ordering::Release);
            let _ = ser_handle.join();
            return Err(e);
        }
    };

    opts.hub.join("ipc-bridge");
    let ipc_res = run_ipc_thread(
        &opts.sock_path,
        ipc_link,
        Arc::clone(&shutdown),
        estop,
        IpcChannels {
            ik: opts.ik,
            rate_hz: opts.rate_hz,
            cmd_tx: EventTx::new(cmd_tx, Arc::clone(&events_refused)),
            traj_tx,
            traj_recycle_rx,
            upload: Upload::None,
            serial_tx: EventTx::new(ipc_to_ser_tx, Arc::clone(&events_refused)),
            telem_rx,
            tape_rx,
            tape_dropped,
            telem_dropped,
            tube_overflow,
            events_refused,
            ser_event_rx: ev_ser_rx,
            health_rx: health,
            rt_event_rx: ev_rt_rx,
            watch_event_rx: watch_rx,
            raw_anchors,
        },
    );

    shutdown.store(true, Ordering::Release);
    let _ = rt_handle.join();
    let _ = ser_handle.join();
    // The serial thread's tap ends with the thread: the writer then drains its queue and seals its last segment.
    if let Some(log) = raw_log
        && !log.join(RAW_LOG_JOIN)
    {
        warn(&format!(
            "sp2-daemon: the raw log did not finish within {} s; its last segment is sealed by the next start's sweep",
            RAW_LOG_JOIN.as_secs()
        ));
    }
    let _ = watch_handle.join();
    ipc_res
}
