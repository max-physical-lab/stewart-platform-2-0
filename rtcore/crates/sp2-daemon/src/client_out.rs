//! The daemon's output to one IPC client: a bounded queue of whole frames, written without waiting (#1328).
//!
//! The ipc thread never blocks on a client's socket. A frame goes into the queue and [`ClientOut::pump`] writes what the socket
//! takes now, keeping the rest, and a frame that was only partly written is finished before the next one starts. What may be
//! lost is only the periodic telemetry: a telemetry frame that finds the queue full, or that a newer one replaces before its
//! first byte was written, is dropped and counted ([`ClientOut::take_drop_report`] tells the client how many). A reply, an event
//! or an anchor that does not fit is not dropped: the client is gone (`gone` says why) and the caller ends the session.

use std::collections::VecDeque;
use std::io::{self, Write};
use std::time::{Duration, Instant};

use crate::protocol::write_ipc_frame;

/// Bytes one client's queue holds. Far above what a client that reads at all leaves unread; a client that does not read
/// reaches it with replies and events alone and is disconnected, with its reason logged.
pub const OUT_QUEUE_BYTES: usize = 256 * 1024;

/// At most one report of the dropped telemetry a second.
const DROP_REPORT_EVERY: Duration = Duration::from_secs(1);

struct Frame {
    bytes: Vec<u8>,
    sample: Option<u8>,
}

pub struct ClientOut {
    frames: VecDeque<Frame>,
    queued: usize,
    /// Bytes of the first frame already on the socket.
    written: usize,
    cap: usize,
    pub(crate) imu_error: Option<String>,
    pub(crate) imu_reply_until: Option<f64>,
    pub(crate) telemetry_dropped: u64,
    reported: u64,
    last_report: Option<Instant>,
    gone: Option<String>,
}

impl ClientOut {
    pub fn new(cap: usize) -> Self {
        Self {
            frames: VecDeque::new(),
            queued: 0,
            written: 0,
            cap,
            imu_error: None,
            imu_reply_until: None,
            telemetry_dropped: 0,
            reported: 0,
            last_report: None,
            gone: None,
        }
    }

    /// Queues a frame that must not be lost. False: it does not fit, or is malformed; the client is gone (see [`Self::gone`]).
    pub fn push(&mut self, kind: u8, payload: &[u8]) -> bool {
        let Some(bytes) = encode(kind, payload) else {
            self.end(format!("a frame of kind 0x{kind:02x} could not be encoded"));
            return false;
        };
        if self.queued + bytes.len() > self.cap {
            let cap = self.cap;
            self.end(format!(
                "its output queue ({cap} bytes) is full: a frame of kind 0x{kind:02x} could not be queued"
            ));
            return false;
        }
        self.queued += bytes.len();
        self.frames.push_back(Frame {
            bytes,
            sample: None,
        });
        true
    }

    /// Only an unsent sample of the same stream can be replaced.
    pub fn push_latest(&mut self, kind: u8, payload: &[u8]) {
        let Some(bytes) = encode(kind, payload) else {
            self.telemetry_dropped += 1;
            return;
        };
        let begun = usize::from(self.written > 0);
        if let Some(at) = self
            .frames
            .iter()
            .skip(begun)
            .rposition(|f| f.sample == Some(kind))
            .map(|i| i + begun)
            && let Some(old) = self.frames.remove(at)
        {
            self.queued -= old.bytes.len();
            self.telemetry_dropped += 1;
        }
        if self.queued + bytes.len() > self.cap {
            self.telemetry_dropped += 1;
            return;
        }
        self.queued += bytes.len();
        self.frames.push_back(Frame {
            bytes,
            sample: Some(kind),
        });
    }

    /// Writes what the socket takes now. A frame partly written stays at the front until it is whole. `Ok`: the socket is full or
    /// the queue is empty. `Err`: the client is gone (EOF or a hard write error).
    pub fn pump(&mut self, w: &mut impl Write) -> io::Result<()> {
        while let Some(front) = self.frames.front() {
            match w.write(&front.bytes[self.written..]) {
                Ok(0) => {
                    return Err(io::Error::new(
                        io::ErrorKind::WriteZero,
                        "ipc client write zero",
                    ));
                }
                Ok(n) => {
                    self.written += n;
                    if self.written == front.bytes.len() {
                        self.queued -= self.written;
                        self.written = 0;
                        self.frames.pop_front();
                    }
                }
                Err(e)
                    if matches!(
                        e.kind(),
                        io::ErrorKind::WouldBlock | io::ErrorKind::Interrupted
                    ) =>
                {
                    return Ok(());
                }
                Err(e) => return Err(e),
            }
        }
        Ok(())
    }

    /// The telemetry dropped since the last report, as a running total, when there is something to say, the queue has room to say
    /// it in and the last report is a second old.
    pub fn take_drop_report(&mut self, now: Instant) -> Option<u64> {
        let due = self
            .last_report
            .is_none_or(|t| now.duration_since(t) >= DROP_REPORT_EVERY);
        if self.telemetry_dropped == self.reported || !due || self.queued >= self.cap / 2 {
            return None;
        }
        self.reported = self.telemetry_dropped;
        self.last_report = Some(now);
        Some(self.telemetry_dropped)
    }

    /// Room for more of what the client reads at its own pace (the tape): the queue is under half full.
    pub fn has_room(&self) -> bool {
        self.queued < self.cap / 2
    }

    pub fn is_empty(&self) -> bool {
        self.frames.is_empty()
    }

    /// Ends the session, with the reason the log gets. The first reason stays.
    pub fn end(&mut self, why: String) {
        self.gone.get_or_insert(why);
    }

    /// Why the session ended, if it did.
    pub fn gone(&self) -> Option<&str> {
        self.gone.as_deref()
    }

    pub fn telemetry_dropped(&self) -> u64 {
        self.telemetry_dropped
    }
}

fn encode(kind: u8, payload: &[u8]) -> Option<Vec<u8>> {
    let mut bytes = Vec::with_capacity(5 + payload.len());
    write_ipc_frame(&mut bytes, kind, payload).ok()?;
    Some(bytes)
}

#[cfg(all(test, machine = "stewart"))]
#[allow(clippy::unwrap_used, clippy::expect_used)]
mod tests {
    use super::*;
    use crate::protocol::{KIND_BIN_TAPE, KIND_BIN_TELEMETRY, KIND_JSON_EVENT};

    /// A socket that takes `room` bytes and then reports WouldBlock, until `open_up` gives it more.
    struct Slow {
        taken: Vec<u8>,
        room: usize,
        hard_error: bool,
    }

    impl Slow {
        fn new(room: usize) -> Self {
            Self {
                taken: Vec::new(),
                room,
                hard_error: false,
            }
        }
        fn open_up(&mut self, more: usize) {
            self.room += more;
        }
    }

    impl Write for Slow {
        fn write(&mut self, buf: &[u8]) -> io::Result<usize> {
            if self.hard_error {
                return Err(io::Error::from(io::ErrorKind::BrokenPipe));
            }
            if self.room == 0 {
                return Err(io::Error::from(io::ErrorKind::WouldBlock));
            }
            let n = buf.len().min(self.room);
            self.taken.extend_from_slice(&buf[..n]);
            self.room -= n;
            Ok(n)
        }
        fn flush(&mut self) -> io::Result<()> {
            Ok(())
        }
    }

    fn whole(kind: u8, payload: &[u8]) -> Vec<u8> {
        encode(kind, payload).unwrap()
    }

    #[test]
    fn a_frame_the_socket_took_in_parts_arrives_whole_and_in_order() {
        let mut out = ClientOut::new(OUT_QUEUE_BYTES);
        assert!(out.push(KIND_JSON_EVENT, b"{\"event\":\"a\"}"));
        assert!(out.push(KIND_JSON_EVENT, b"{\"event\":\"b\"}"));
        let mut sock = Slow::new(7);
        out.pump(&mut sock).unwrap();
        assert!(
            !out.is_empty(),
            "the socket took 7 bytes: the frame is not whole"
        );
        for _ in 0..10 {
            sock.open_up(5);
            out.pump(&mut sock).unwrap();
        }
        assert!(out.is_empty());
        let mut want = whole(KIND_JSON_EVENT, b"{\"event\":\"a\"}");
        want.extend(whole(KIND_JSON_EVENT, b"{\"event\":\"b\"}"));
        assert_eq!(
            sock.taken, want,
            "a frame cut by a full socket must be finished, not dropped"
        );
    }

    #[test]
    fn a_newer_telemetry_frame_replaces_the_one_not_begun_and_each_replaced_is_counted() {
        let mut out = ClientOut::new(OUT_QUEUE_BYTES);
        for n in 0..5u8 {
            out.push_latest(KIND_BIN_TELEMETRY, &[n; 8]);
        }
        assert_eq!(out.telemetry_dropped(), 4);
        let mut sock = Slow::new(1 << 16);
        out.pump(&mut sock).unwrap();
        assert_eq!(
            sock.taken,
            whole(KIND_BIN_TELEMETRY, &[4; 8]),
            "only the newest reaches the client"
        );
    }

    #[test]
    fn a_telemetry_frame_already_begun_is_finished_and_the_newer_one_follows() {
        let mut out = ClientOut::new(OUT_QUEUE_BYTES);
        out.push_latest(KIND_BIN_TELEMETRY, &[1; 8]);
        let mut sock = Slow::new(4);
        out.pump(&mut sock).unwrap();
        assert!(out.push(KIND_JSON_EVENT, b"reply"));
        out.push_latest(KIND_JSON_EVENT, b"imu1");
        out.push_latest(KIND_BIN_TELEMETRY, &[2; 8]);
        assert_eq!(
            out.telemetry_dropped(),
            0,
            "the begun frame is not a stale one: it goes out whole"
        );
        out.push_latest(KIND_JSON_EVENT, b"imu2");
        assert_eq!(out.telemetry_dropped(), 1);
        out.push_latest(KIND_BIN_TELEMETRY, &[3; 8]);
        assert_eq!(out.telemetry_dropped(), 2);
        sock.open_up(1 << 16);
        out.pump(&mut sock).unwrap();
        let mut want = whole(KIND_BIN_TELEMETRY, &[1; 8]);
        want.extend(whole(KIND_JSON_EVENT, b"reply"));
        want.extend(whole(KIND_JSON_EVENT, b"imu2"));
        want.extend(whole(KIND_BIN_TELEMETRY, &[3; 8]));
        assert_eq!(sock.taken, want);
    }

    #[test]
    fn telemetry_that_does_not_fit_is_dropped_and_counted_but_a_reply_that_does_not_fit_ends_the_session()
     {
        let frame = whole(KIND_JSON_EVENT, &[b'x'; 100]).len();
        let mut out = ClientOut::new(frame * 2);
        assert!(out.push(KIND_JSON_EVENT, &[b'x'; 100]));
        assert!(out.push(KIND_JSON_EVENT, &[b'x'; 100]));
        out.push_latest(KIND_BIN_TELEMETRY, &[0; 8]);
        assert_eq!(out.telemetry_dropped(), 1);
        assert!(
            out.gone().is_none(),
            "dropping telemetry is not a reason to end the session"
        );
        assert!(!out.push(KIND_JSON_EVENT, &[b'x'; 100]));
        let why = out
            .gone()
            .expect("a reply that cannot be queued must end the session");
        assert!(why.contains("queue") && why.contains("0x83"), "{why}");
    }

    #[test]
    fn the_tape_waits_for_room_instead_of_being_dropped() {
        let mut out = ClientOut::new(1000);
        assert!(out.has_room());
        assert!(out.push(KIND_BIN_TAPE, &[0; 600]));
        assert!(!out.has_room(), "a queue over half full takes no more tape");
        let mut sock = Slow::new(1 << 16);
        out.pump(&mut sock).unwrap();
        assert!(out.has_room());
        assert_eq!(out.telemetry_dropped(), 0);
    }

    #[test]
    fn the_drop_count_is_reported_once_a_second_when_there_is_room() {
        let mut out = ClientOut::new(OUT_QUEUE_BYTES);
        let t0 = Instant::now();
        assert_eq!(
            out.take_drop_report(t0),
            None,
            "nothing dropped, nothing to say"
        );
        out.push_latest(KIND_BIN_TELEMETRY, &[0; 8]);
        out.push_latest(KIND_BIN_TELEMETRY, &[1; 8]);
        assert_eq!(out.take_drop_report(t0), Some(1));
        assert_eq!(out.take_drop_report(t0), None, "reported once");
        out.push_latest(KIND_BIN_TELEMETRY, &[2; 8]);
        assert_eq!(
            out.take_drop_report(t0 + Duration::from_millis(500)),
            None,
            "not twice inside a second"
        );
        assert_eq!(
            out.take_drop_report(t0 + Duration::from_secs(1)),
            Some(2),
            "the running total"
        );
    }

    /// The report is an event, and an event that does not fit ends the session: a client that is behind must not lose it for being told so.
    #[test]
    fn the_drop_count_waits_until_the_queue_has_room_for_it() {
        let mut out = ClientOut::new(200);
        assert!(out.push(KIND_JSON_EVENT, &[b'x'; 150]));
        out.push_latest(KIND_BIN_TELEMETRY, &[0; 100]);
        assert_eq!(out.telemetry_dropped(), 1);
        assert_eq!(out.take_drop_report(Instant::now()), None);
        out.pump(&mut Slow::new(1 << 16)).unwrap();
        assert_eq!(out.take_drop_report(Instant::now()), Some(1));
    }

    #[test]
    fn a_hard_write_error_is_the_clients_end() {
        let mut out = ClientOut::new(OUT_QUEUE_BYTES);
        assert!(out.push(KIND_JSON_EVENT, b"{}"));
        let mut sock = Slow::new(100);
        sock.hard_error = true;
        assert_eq!(
            out.pump(&mut sock).unwrap_err().kind(),
            io::ErrorKind::BrokenPipe
        );
    }
}
