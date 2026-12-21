use std::io::Read;
use std::os::unix::net::UnixStream;
use std::thread;
use std::time::{Duration, Instant};

use sp2_daemon::protocol::*;

/// Read one whole IPC frame from the daemon, blocking: the test client's side of `FrameReader` (the daemon's non-blocking
/// reader), looped until a frame completes. `FrameReader` never reads past the frame, so a fresh one per call loses nothing.
pub(crate) fn read_ipc_frame(r: &mut impl Read) -> std::io::Result<(u8, Vec<u8>)> {
    let mut reader = FrameReader::new();
    loop {
        if let Some(frame) = reader.try_read(r)? {
            return Ok(frame);
        }
    }
}

/// Reads IPC events until one matches or `within` passes.
pub(crate) fn await_event(
    stream: &mut UnixStream,
    want: impl Fn(&IpcEvent) -> bool,
    within: Duration,
) -> Option<IpcEvent> {
    let deadline = Instant::now() + within;
    while Instant::now() < deadline {
        if let Ok((kind, payload)) = read_ipc_frame(stream)
            && kind == KIND_JSON_EVENT
        {
            let ev: IpcEvent = serde_json::from_slice(&payload).unwrap();
            if want(&ev) {
                return Some(ev);
            }
        }
    }
    None
}

/// Reads telemetry until the link is up (flags bit0), or `within` passes.
pub(crate) fn await_link_up(stream: &mut UnixStream, within: Duration) -> bool {
    let deadline = Instant::now() + within;
    while Instant::now() < deadline {
        if let Ok((kind, payload)) = read_ipc_frame(stream)
            && kind == KIND_BIN_TELEMETRY
        {
            let snap = TelemetrySnapshot::from_bytes(&payload).unwrap();
            if snap.flags & 1 != 0 {
                return true;
            }
        }
    }
    false
}

/// Every IPC event read over `within`.
pub(crate) fn events_for(stream: &mut UnixStream, within: Duration) -> Vec<IpcEvent> {
    let mut got = Vec::new();
    let deadline = Instant::now() + within;
    while Instant::now() < deadline {
        if let Ok((kind, payload)) = read_ipc_frame(stream)
            && kind == KIND_JSON_EVENT
        {
            got.push(serde_json::from_slice(&payload).unwrap());
        }
    }
    got
}

/// The silences (`ThreadStall`, ms) of `thread` of `min_ms` or more among `events`.
pub(crate) fn stalls_of(events: &[IpcEvent], thread: &str, min_ms: f64) -> Vec<f64> {
    events
        .iter()
        .filter_map(|ev| match ev {
            IpcEvent::ThreadStall { thread: t, ms, .. } if t == thread && *ms >= min_ms => {
                Some(*ms)
            }
            _ => None,
        })
        .collect()
}

/// How long a test waits for a daemon's socket to listen. The daemon spawns its threads before it binds
/// (`run_daemon` in lib.rs), so on a loaded runner the bind can take seconds of wall time while the test
/// thread is simply not scheduled: a fixed try count judged that scheduling luck, not the daemon (#1681:
/// three tests panicked here under full-suite load while passing alone). The wait judges on the connect
/// succeeding; this is only the bound that ends a daemon that never listens. Half the turn budget, so a
/// wedged start still fails inside the turn the watchdog names.
pub(crate) const CONNECT_BUDGET: Duration = Duration::from_secs(60);

/// Connects to the daemon's socket once it listens, or gives up after `within`.
pub(crate) fn try_connect_until(
    sock_path: &std::path::Path,
    within: Duration,
) -> Option<UnixStream> {
    let deadline = Instant::now() + within;
    loop {
        if let Ok(s) = UnixStream::connect(sock_path) {
            return Some(s);
        }
        if Instant::now() >= deadline {
            return None;
        }
        thread::sleep(Duration::from_millis(20));
    }
}

/// Connects to the daemon's socket once it listens.
pub(crate) fn connect_when_listening(sock_path: &std::path::Path) -> UnixStream {
    let stream = try_connect_until(sock_path, CONNECT_BUDGET);
    assert!(
        stream.is_some(),
        "connect to sp2-daemon unix socket at {sock_path:?}"
    );
    stream.unwrap()
}

/// Reads IPC events as JSON until one matches or `within` passes.
pub(crate) fn await_json_event(
    stream: &mut UnixStream,
    want: impl Fn(&serde_json::Value) -> bool,
    within: Duration,
) -> Option<serde_json::Value> {
    let deadline = Instant::now() + within;
    while Instant::now() < deadline {
        if let Ok((kind, payload)) = read_ipc_frame(stream)
            && kind == KIND_JSON_EVENT
        {
            let ev: serde_json::Value = serde_json::from_slice(&payload).unwrap();
            if want(&ev) {
                return Some(ev);
            }
        }
    }
    None
}
