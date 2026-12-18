//! The raw link log: every byte that crosses the serial link, stamped with the link time it crossed at, written as the
//! segment files `host/base/eventlog.py` reads back (`read_raw`, `segments`, `sweep`).
//!
//! The serial thread pushes whole records into a byte ring of [`QUEUE_BYTES`] and never waits on the disk: a record that
//! does not fit is dropped and counted, so the ring holds at most that many bytes (#1352). A push allocates nothing
//! (#1353): the record is built in a buffer the tap keeps. The writer thread takes at most one chunk off the ring per pass
//! (`READ_CHUNK` bytes), cuts what it took into records and appends them to `<base>.<n>.part`, holding its lock. So a
//! stalled disk holds the ring, plus outside it one chunk, one flush batch and two records. At rotation the finished
//! segment goes to the sealer thread, which compresses it to `<base>.<n>.gz` (gzip level 1), reads that back and compares
//! it, keeps the mtime, renames it into place and removes the `.part`. A failed write stops the log: every later record is
//! counted as dropped, as in `host/base/eventlog.py`.

// Diagnostics go through `warn`, which cannot panic (#1356); a bare `eprintln!` here would panic the writer when stderr is gone.
#![deny(clippy::print_stderr)]

use std::collections::VecDeque;
use std::fs::{self, File, OpenOptions};
use std::io::{self, Read, Write};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering, fence};
use std::sync::{Arc, Mutex, PoisonError, mpsc};
use std::thread::{self, JoinHandle};
use std::time::{Duration, Instant};

use flate2::Compression;
use flate2::read::GzDecoder;
use flate2::write::GzEncoder;
use rtrb::{Consumer, Producer, RingBuffer};

/// Bytes of a record header: `<dBI` (link time as f64, direction as u8, payload length as u32), little-endian.
pub const HEADER_LEN: usize = 13;
/// Host to board (`host/base/eventlog.py` DOWN).
pub const DOWN: u8 = 0;
/// Board to host (`host/base/eventlog.py` UP).
pub const UP: u8 = 1;
/// Rotation size (`host/base/eventlog.py` SEGMENT).
pub const SEGMENT_BYTES: u64 = 32 << 20;
/// Bytes the ring holds before a record is dropped: the most a stalled writer can keep in the daemon (#1352). Replaces the
/// record count of `host/base/eventlog.py` QUEUE, which bounded nothing when records are large.
pub const QUEUE_BYTES: usize = 8 << 20;
/// Silence after which a log with the link up counts as quiet (see [`QuietWatch`]).
pub const QUIET_LIMIT_S: f64 = 60.0;

/// Bytes queued before the writer writes them out.
const FLUSH_BYTES: usize = 1 << 20;
/// Most bytes the writer takes off the ring in one pass. A stalled disk holds the ring and at most this much more (#1352).
const READ_CHUNK: usize = FLUSH_BYTES;
/// Longest payload in one record; longer data is split into records with the same link time.
const MAX_PAYLOAD: usize = 1 << 20;
/// Sleep of the writer when the ring is empty.
const IDLE: Duration = Duration::from_millis(5);
/// gzip level of sealed segments (`host/base/eventlog.py` seal default).
const GZIP_LEVEL: u32 = 1;

/// Appends one record, byte for byte `host/base/eventlog.py`'s `HEAD.pack(t, direction, len(payload)) + payload`.
fn encode_into(out: &mut Vec<u8>, t: f64, direction: u8, payload: &[u8]) {
    debug_assert!(payload.len() <= MAX_PAYLOAD);
    out.extend_from_slice(&t.to_le_bytes());
    out.push(direction);
    out.extend_from_slice(&(payload.len() as u32).to_le_bytes());
    out.extend_from_slice(payload);
}

/// One record in a fresh buffer: the format's definition for tests and fixtures.
pub fn encode(t: f64, direction: u8, payload: &[u8]) -> Vec<u8> {
    let mut rec = Vec::with_capacity(HEADER_LEN + payload.len());
    encode_into(&mut rec, t, direction, payload);
    rec
}

/// A diagnostic to stderr. A failed stderr write is not the log's failure, so its result is dropped: a panic here would take
/// the writer or sealer thread down with the records it holds (#1356).
fn warn(msg: &str) {
    warn_to(&mut io::stderr().lock(), msg);
}

fn warn_to(out: &mut impl Write, msg: &str) {
    let _ = writeln!(out, "{msg}");
}

/// Counters the log keeps; any thread may read them.
#[derive(Debug, Default)]
pub struct RawStats {
    /// Bytes appended to segment files, headers included.
    pub appended_bytes: AtomicU64,
    /// Records appended to segment files.
    pub appended_records: AtomicU64,
    /// Records not written: the ring was full, or the log had stopped.
    pub dropped: AtomicU64,
    /// Write errors (the first one stops the log).
    pub errors: AtomicU64,
    /// Segments opened so far.
    pub segments_opened: AtomicU64,
    /// The log has stopped writing.
    pub failed: AtomicBool,
    /// Why it stopped: the first write error (later ones are only counted).
    first_error: Mutex<Option<String>>,
}

impl RawStats {
    /// The error that stopped the log, once it has stopped.
    pub fn failure(&self) -> Option<String> {
        self.first_error
            .lock()
            .unwrap_or_else(PoisonError::into_inner)
            .clone()
    }

    fn record_failure(&self, e: &io::Error) {
        self.first_error
            .lock()
            .unwrap_or_else(PoisonError::into_inner)
            .get_or_insert_with(|| e.to_string());
    }
}

/// The anchor of one segment, taken when it opens: the link time `t` it opened at, with the wall clock `wall` (epoch seconds),
/// the monotonic clock `mono` and the `scale` link seconds run at per monotonic second, all at the same instant. The host
/// writes the same pair as its `clock` line (`host/base/eventlog.py` `_anchor`, #1067).
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct RawAnchor {
    pub segment: u64,
    pub t: f64,
    pub wall: f64,
    pub mono: f64,
    pub scale: f64,
}

/// Most anchors [`AnchorLog`] keeps for clients that connect later (#1444). The oldest go first, and each is counted.
pub const ANCHOR_CAP: usize = 4096;

/// The anchors of the segments opened so far, for the clients that connect after a segment opened (#1444). A client takes
/// every anchor from the first one on and then the ones that follow, so a late client still learns where each segment sits
/// on the link clock. Only the pushes and the reads lock; the serial thread does neither.
#[derive(Debug, Default)]
pub struct AnchorLog {
    list: Mutex<VecDeque<RawAnchor>>,
    dropped: AtomicU64,
}

impl AnchorLog {
    /// Adds the anchor of a segment that opened. At [`ANCHOR_CAP`] the oldest is dropped and counted.
    pub fn push(&self, anchor: RawAnchor) {
        let mut list = self.list.lock().unwrap_or_else(PoisonError::into_inner);
        if list.len() >= ANCHOR_CAP {
            list.pop_front();
            self.dropped.fetch_add(1, Ordering::Relaxed);
        }
        list.push_back(anchor);
    }

    /// Fills `out` with the anchors of segments `from` and later, oldest first (clears it first).
    pub fn since(&self, from: u64, out: &mut Vec<RawAnchor>) {
        out.clear();
        let list = self.list.lock().unwrap_or_else(PoisonError::into_inner);
        out.extend(list.iter().rev().take_while(|a| a.segment >= from).copied());
        out.reverse();
    }

    /// Anchors dropped to stay within [`ANCHOR_CAP`].
    pub fn dropped(&self) -> u64 {
        self.dropped.load(Ordering::Relaxed)
    }
}

/// The serial thread's end of the log. Pushing never waits: a record that does not fit the ring is dropped and counted.
pub struct RawTap {
    producer: Producer<u8>,
    /// The link time now, in seconds. Read once per push, so each record carries the time it crossed at.
    now: Box<dyn FnMut() -> f64 + Send>,
    stats: Arc<RawStats>,
    /// The record being built. Reserved at start and reused, so a push allocates nothing (#1353).
    scratch: Vec<u8>,
}

impl RawTap {
    fn new(
        producer: Producer<u8>,
        now: Box<dyn FnMut() -> f64 + Send>,
        stats: Arc<RawStats>,
    ) -> Self {
        Self {
            producer,
            now,
            stats,
            scratch: Vec::with_capacity(HEADER_LEN + MAX_PAYLOAD),
        }
    }

    /// Bytes the board sent us, stamped with the link time now.
    pub fn up(&mut self, data: &[u8]) {
        let t = (self.now)();
        self.push_at(t, UP, data);
    }

    /// Bytes we sent the board, stamped with the link time now.
    pub fn down(&mut self, data: &[u8]) {
        let t = (self.now)();
        self.push_at(t, DOWN, data);
    }

    /// A record with link time `t`. Empty data is one empty record, as in `host/base/eventlog.py`; longer data than
    /// `MAX_PAYLOAD` becomes several records with the same `t`. A NaN `t` (the link clock unreadable) is written as NaN,
    /// as the Python writer writes whatever its clock returns: the bytes are kept, and their time is unknown.
    pub fn push_at(&mut self, t: f64, direction: u8, data: &[u8]) {
        if data.is_empty() {
            self.enqueue(t, direction, &[]);
        }
        for piece in data.chunks(MAX_PAYLOAD) {
            self.enqueue(t, direction, piece);
        }
    }

    /// Puts one whole record in the ring or counts it dropped: the ring takes a record all at once or not at all.
    fn enqueue(&mut self, t: f64, direction: u8, payload: &[u8]) {
        self.scratch.clear();
        encode_into(&mut self.scratch, t, direction, payload);
        if self.producer.push_entire_slice(&self.scratch).is_err() {
            self.stats.dropped.fetch_add(1, Ordering::Relaxed);
        }
    }
}

#[cfg(test)]
impl RawTap {
    /// A tap into a bare ring, stamping every record with `t`, for tests outside this module: the consumer holds the encoded records.
    pub(crate) fn into_ring(t: f64) -> (Self, Consumer<u8>) {
        let (producer, consumer) = RingBuffer::new(QUEUE_BYTES);
        (
            Self::new(producer, Box::new(move || t), Arc::default()),
            consumer,
        )
    }
}

/// What [`RawLog::start`] needs.
pub struct RawLogConfig {
    /// Segments are `<base>.<n>`: `.part` while open, `.gz` once sealed.
    pub base: PathBuf,
    /// The first number to try. The caller counts the segments that already exist, twins included.
    pub first_segment: u64,
    pub segment_bytes: u64,
    /// Bytes the ring holds before a record is dropped (see [`QUEUE_BYTES`]).
    pub queue_bytes: usize,
    /// The link time now, in seconds. Each record is stamped with it when it is pushed.
    pub now: Box<dyn FnMut() -> f64 + Send>,
}

/// The handle of one raw log: its writer thread and its counters.
pub struct RawLog {
    writer: Option<JoinHandle<()>>,
    stats: Arc<RawStats>,
}

impl RawLog {
    /// Sweeps the folder, opens the first free segment and starts the writer and sealer threads. Returns the serial
    /// thread's tap and the handle. `opened(n)` is told each segment as it opens.
    pub fn start(
        cfg: RawLogConfig,
        opened: Box<dyn FnMut(u64) + Send>,
    ) -> io::Result<(RawTap, RawLog)> {
        if cfg.queue_bytes < HEADER_LEN + MAX_PAYLOAD || cfg.segment_bytes == 0 {
            return Err(io::Error::new(
                io::ErrorKind::InvalidInput,
                "raw log: the ring must hold one largest record, and segments must be non-zero",
            ));
        }
        let RawLogConfig {
            base,
            first_segment,
            segment_bytes,
            queue_bytes,
            now,
        } = cfg;
        let dir = parent_dir(&base).to_path_buf();
        fs::create_dir_all(&dir)?;
        let stats = Arc::new(RawStats::default());
        let (sealer_tx, sealer_rx) = mpsc::channel();
        let sealer = thread::Builder::new()
            .name("raw-seal".to_string())
            .spawn(move || run_sealer(&dir, sealer_rx))?;
        let mut writer = Writer {
            base,
            next: first_segment,
            segment_bytes,
            open: None,
            pending: Vec::new(),
            pending_records: 0,
            sealer: sealer_tx,
            stats: Arc::clone(&stats),
            opened,
        };
        writer.open_next()?;
        let (producer, consumer) = RingBuffer::new(queue_bytes);
        let handle = thread::Builder::new()
            .name("raw-log".to_string())
            .spawn(move || run_writer(consumer, writer, sealer))?;
        let tap = RawTap::new(producer, now, Arc::clone(&stats));
        Ok((
            tap,
            RawLog {
                writer: Some(handle),
                stats,
            },
        ))
    }

    /// The counters.
    pub fn stats(&self) -> &RawStats {
        &self.stats
    }

    /// The counters, shared: the serial thread watches the log's byte count through them.
    pub fn counters(&self) -> Arc<RawStats> {
        Arc::clone(&self.stats)
    }

    /// Waits up to `limit` for the writer to end. It ends once the tap is dropped and its queue is written and sealed.
    /// Returns false if it is still running; its thread then ends on its own.
    pub fn join(mut self, limit: Duration) -> bool {
        let Some(handle) = self.writer.take() else {
            return true;
        };
        let deadline = Instant::now() + limit;
        while !handle.is_finished() {
            if Instant::now() >= deadline {
                return false;
            }
            thread::sleep(Duration::from_millis(5));
        }
        handle.join().is_ok()
    }
}

/// The segment being written: `<base>.<n>.part`, locked until it is closed.
struct Open {
    file: File,
    part: PathBuf,
    /// Bytes of the segment so far, queued ones included: the rotation rule counts the whole record.
    size: u64,
}

struct Writer {
    base: PathBuf,
    /// The next number to try.
    next: u64,
    segment_bytes: u64,
    /// The segment being written. None once a write has failed: the log has stopped.
    open: Option<Open>,
    /// Whole records queued for the open segment, not yet written.
    pending: Vec<u8>,
    pending_records: u64,
    sealer: mpsc::Sender<PathBuf>,
    stats: Arc<RawStats>,
    opened: Box<dyn FnMut(u64) + Send>,
}

impl Writer {
    /// Queues one whole record, rotating first if it would not fit. A record larger than a segment gets a segment alone.
    fn append(&mut self, rec: &[u8]) {
        let len = rec.len() as u64;
        if self
            .open
            .as_ref()
            .is_some_and(|o| o.size > 0 && o.size + len > self.segment_bytes)
        {
            self.rotate();
        }
        let Some(open) = self.open.as_mut() else {
            self.stats.dropped.fetch_add(1, Ordering::Relaxed);
            return;
        };
        open.size += len;
        self.pending.extend_from_slice(rec);
        self.pending_records += 1;
        if self.pending.len() >= FLUSH_BYTES {
            self.flush();
        }
    }

    /// Writes the queued records to the open segment.
    fn flush(&mut self) {
        if self.pending.is_empty() {
            return;
        }
        let bytes = self.pending.len() as u64;
        let records = self.pending_records;
        let written = match self.open.as_mut() {
            Some(open) => open.file.write_all(&self.pending),
            None => Err(io::Error::other("no segment is open")),
        };
        match written {
            Ok(()) => {
                self.stats
                    .appended_bytes
                    .fetch_add(bytes, Ordering::Relaxed);
                self.stats
                    .appended_records
                    .fetch_add(records, Ordering::Relaxed);
            }
            Err(e) => self.fail(&e, records),
        }
        self.pending.clear();
        self.pending_records = 0;
    }

    /// Stops the log after a failed write: the file is closed and every later record is dropped.
    fn fail(&mut self, e: &io::Error, records: u64) {
        self.open = None;
        self.stats.record_failure(e);
        self.stats.errors.fetch_add(1, Ordering::Relaxed);
        self.stats.dropped.fetch_add(records, Ordering::Relaxed);
        self.stats.failed.store(true, Ordering::Release);
        warn(&format!(
            "sp2-daemon raw log: cannot write a segment: {e}; the log has stopped and counts what it drops"
        ));
    }

    /// Appends each whole record at the front of `bytes` and returns how many bytes that took. The rest is a record still
    /// arriving, which the caller keeps for the next pass.
    fn append_records(&mut self, bytes: &[u8]) -> usize {
        let mut at = 0;
        while bytes.len() - at >= HEADER_LEN {
            let len = u32::from_le_bytes([
                bytes[at + 9],
                bytes[at + 10],
                bytes[at + 11],
                bytes[at + 12],
            ]) as usize;
            let end = at + HEADER_LEN + len;
            if end > bytes.len() {
                break;
            }
            self.append(&bytes[at..end]);
            at = end;
        }
        at
    }

    /// Closes the open segment and opens the next one. A failed write leaves the log stopped.
    fn rotate(&mut self) {
        self.flush();
        if self.open.is_none() {
            return;
        }
        self.seal_open();
        if let Err(e) = self.open_next() {
            self.fail(&e, 0);
        }
    }

    /// Closes the open segment and hands it to the sealer.
    fn seal_open(&mut self) {
        if let Some(open) = self.open.take() {
            // Closing releases the lock: from here a sweep in another process may seal the segment.
            drop(open.file);
            // A sealer that is gone leaves the `.part` for the next start's sweep.
            let _ = self.sealer.send(open.part);
        }
    }

    /// Creates the next free `<base>.<n>.part`, locks it and announces it.
    fn open_next(&mut self) -> io::Result<()> {
        loop {
            let n = self.next;
            self.next += 1;
            if segment_taken(&self.base, n) {
                continue;
            }
            let part = segment_path(&self.base, n, "part");
            let file = match OpenOptions::new().write(true).create_new(true).open(&part) {
                Ok(file) => file,
                Err(e) if e.kind() == io::ErrorKind::AlreadyExists => continue,
                Err(e) => return Err(e),
            };
            file.lock()?;
            self.open = Some(Open {
                file,
                part,
                size: 0,
            });
            self.stats.segments_opened.fetch_add(1, Ordering::Relaxed);
            (self.opened)(n);
            return Ok(());
        }
    }

    /// The end: writes what is queued and hands the last segment to the sealer.
    fn close(&mut self) {
        self.flush();
        self.seal_open();
    }
}

/// Moves up to `limit` bytes off the ring onto the end of `carry`. Returns how many it moved.
fn take_chunk(consumer: &mut Consumer<u8>, carry: &mut Vec<u8>, limit: usize) -> usize {
    let n = consumer.slots().min(limit);
    if n == 0 {
        return 0;
    }
    let Ok(chunk) = consumer.read_chunk(n) else {
        return 0;
    };
    let (first, second) = chunk.as_slices();
    carry.extend_from_slice(first);
    carry.extend_from_slice(second);
    chunk.commit_all();
    n
}

fn run_writer(mut consumer: Consumer<u8>, mut writer: Writer, sealer: JoinHandle<()>) {
    // Bytes taken off the ring whose record has not all arrived yet.
    let mut carry: Vec<u8> = Vec::new();
    loop {
        // Read the producer's state before draining: once it is gone, what it pushed is all there is.
        let gone = consumer.is_abandoned();
        if gone {
            // rtrb's contract after `is_abandoned` returns true: the producer's last pushes are visible after this fence.
            fence(Ordering::Acquire);
        }
        let taken = take_chunk(&mut consumer, &mut carry, READ_CHUNK);
        let used = writer.append_records(&carry);
        carry.drain(..used);
        writer.flush();
        if taken == 0 {
            if gone {
                break;
            }
            thread::sleep(IDLE);
        }
    }
    if !carry.is_empty() {
        // The producer pushes whole records only, so these bytes are a record it never finished: counted, not written.
        writer.stats.dropped.fetch_add(1, Ordering::Relaxed);
    }
    writer.close();
    // Dropping the writer ends the sealer's queue after the last segment.
    drop(writer);
    let _ = sealer.join();
}

fn run_sealer(dir: &Path, parts: mpsc::Receiver<PathBuf>) {
    sweep(dir);
    for part in parts {
        if let Err(e) = seal(&part) {
            warn(&format!(
                "sp2-daemon raw log: cannot seal {}: {e}; it stays a .part and the next start's sweep seals it",
                part.display()
            ));
        }
    }
}

/// `<base>.<n>` with `.<ext>` after it (`part` or `gz`); an empty `ext` is the plain segment name.
fn segment_path(base: &Path, n: u64, ext: &str) -> PathBuf {
    let mut name = base.as_os_str().to_owned();
    name.push(format!(".{n}"));
    if !ext.is_empty() {
        name.push(format!(".{ext}"));
    }
    PathBuf::from(name)
}

/// Whether segment `n` exists in any of its forms: plain, sealed or open.
fn segment_taken(base: &Path, n: u64) -> bool {
    ["", "gz", "part"]
        .iter()
        .any(|ext| segment_path(base, n, ext).exists())
}

fn parent_dir(path: &Path) -> &Path {
    match path.parent() {
        Some(p) if !p.as_os_str().is_empty() => p,
        _ => Path::new("."),
    }
}

/// Seals one closed segment: `<base>.<n>.part` becomes `<base>.<n>.gz`. A segment another process has sealed meanwhile
/// is not an error.
pub fn seal(part: &Path) -> io::Result<()> {
    let file = match File::open(part) {
        Ok(file) => file,
        Err(e) if e.kind() == io::ErrorKind::NotFound => return Ok(()),
        Err(e) => return Err(e),
    };
    file.lock()?;
    seal_locked(&file, part)
}

/// Seals a segment whose lock `src` holds: gzip to a temporary, read it back and compare, then rename and remove the
/// original. A failure at any step keeps the original.
fn seal_locked(src: &File, part: &Path) -> io::Result<()> {
    let name = part
        .to_str()
        .ok_or_else(|| io::Error::new(io::ErrorKind::InvalidInput, "segment name is not UTF-8"))?;
    let stem = name
        .strip_suffix(".part")
        .ok_or_else(|| io::Error::new(io::ErrorKind::InvalidInput, "not a .part segment"))?;
    let dst = PathBuf::from(format!("{stem}.gz"));
    let tmp = PathBuf::from(format!("{stem}.gz.part"));

    let meta = src.metadata()?;
    let mut data = Vec::new();
    let mut reader: &File = src;
    reader.read_to_end(&mut data)?;
    let packed = gzip(&data)?;
    {
        let mut out = File::create(&tmp)?;
        out.write_all(&packed)?;
        out.sync_all()?;
    }
    if gunzip(&fs::read(&tmp)?)? != data {
        let _ = fs::remove_file(&tmp);
        return Err(io::Error::other(
            "the compressed copy does not read back to the same bytes",
        ));
    }
    fs::set_permissions(&tmp, meta.permissions())?;
    File::options()
        .write(true)
        .open(&tmp)?
        .set_modified(meta.modified()?)?;
    fs::rename(&tmp, &dst)?;
    File::open(parent_dir(part))?.sync_all()?;
    fs::remove_file(part)
}

/// Seals the segments a dead writer left open in `dir` (`host/base/eventlog.py` `sweep`): each `<base>.raw.<n>.part` that no one
/// holds the lock of and that has bytes. An empty one stays, since its writer may not have locked it yet.
pub fn sweep(dir: &Path) {
    let Ok(entries) = fs::read_dir(dir) else {
        return;
    };
    for entry in entries.flatten() {
        let part = entry.path();
        let Some(name) = part.file_name().and_then(|n| n.to_str()) else {
            continue;
        };
        if !is_open_segment_name(name) {
            continue;
        }
        let Ok(file) = File::open(&part) else {
            continue;
        };
        // Held by a live writer (or gone since listed): leave it alone.
        if file.try_lock().is_err() {
            continue;
        }
        if !file.metadata().is_ok_and(|m| m.len() > 0) {
            continue;
        }
        if let Err(e) = seal_locked(&file, &part) {
            warn(&format!(
                "sp2-daemon raw log: cannot seal {}: {e}; it stays a .part",
                part.display()
            ));
        }
    }
}

/// `…raw.<digits>.part`, the name `sweep` looks at.
fn is_open_segment_name(name: &str) -> bool {
    let Some(stem) = name.strip_suffix(".part") else {
        return false;
    };
    let Some((_, n)) = stem.rsplit_once(".raw.") else {
        return false;
    };
    !n.is_empty() && n.bytes().all(|b| b.is_ascii_digit())
}

fn gzip(data: &[u8]) -> io::Result<Vec<u8>> {
    let mut enc = GzEncoder::new(Vec::new(), Compression::new(GZIP_LEVEL));
    enc.write_all(data)?;
    enc.finish()
}

fn gunzip(packed: &[u8]) -> io::Result<Vec<u8>> {
    let mut out = Vec::new();
    GzDecoder::new(packed).read_to_end(&mut out)?;
    Ok(out)
}

/// Watches the log for silence: no bytes appended for more than `limit_s` while the link is up. With the link up the
/// board streams, so a silent log then means nothing is being written to it (no call site, or a writer that stopped).
#[derive(Debug)]
pub struct QuietWatch {
    limit_s: f64,
    last_bytes: u64,
    /// When the log last grew, or the link came up, while the link is up. None while it is down.
    since: Option<f64>,
    /// A silence has been reported and not yet cleared.
    quiet: bool,
}

/// A transition [`QuietWatch`] reports.
#[derive(Debug, Clone, Copy, PartialEq)]
pub enum QuietEvent {
    /// The log has been silent with the link up for `for_s` seconds.
    Silent { for_s: f64 },
    /// The silence ended: bytes were appended, or the link went down.
    Cleared,
}

impl QuietWatch {
    pub fn new(limit_s: f64) -> Self {
        Self {
            limit_s,
            last_bytes: 0,
            since: None,
            quiet: false,
        }
    }

    /// One observation: whether the link is up, the log's appended byte count, and the monotonic time `now` in seconds.
    /// Reports each transition once.
    pub fn observe(&mut self, link_up: bool, bytes: u64, now: f64) -> Option<QuietEvent> {
        let grew = bytes > self.last_bytes;
        self.last_bytes = bytes;
        if !link_up || grew {
            self.since = link_up.then_some(now);
            return std::mem::take(&mut self.quiet).then_some(QuietEvent::Cleared);
        }
        let since = *self.since.get_or_insert(now);
        let for_s = now - since;
        if !self.quiet && for_s > self.limit_s {
            self.quiet = true;
            return Some(QuietEvent::Silent { for_s });
        }
        None
    }
}

/// Seconds between two reports of a growing drop count: a log that drops a record per tick must not send an event per tick.
pub const DROP_REPORT_S: f64 = 1.0;

/// What [`HealthWatch`] reports of the log's counters.
#[derive(Debug, Clone, PartialEq)]
pub enum RawHealth {
    /// Records not written (the ring was full, or the log had stopped): the running total.
    Dropped { dropped: u64 },
    /// The log stopped writing, once, with the first error that stopped it.
    Failed {
        errors: u64,
        dropped: u64,
        reason: String,
    },
}

/// Watches the log's counters so a record that is lost and a log that stopped are never silent (rule 13, #1445). It reports
/// the failure once and a growing drop count at most every [`DROP_REPORT_S`]. A report counts as made only once the caller
/// says it was sent ([`HealthWatch::sent`]): an event ring that is full leaves it to be offered again.
#[derive(Debug, Default)]
pub struct HealthWatch {
    reported_dropped: u64,
    last_report_s: Option<f64>,
    failed_reported: bool,
}

impl HealthWatch {
    /// What to report now, at monotonic time `now` seconds, or None.
    pub fn observe(&self, stats: &RawStats, now: f64) -> Option<RawHealth> {
        let dropped = stats.dropped.load(Ordering::Relaxed);
        if stats.failed.load(Ordering::Acquire) && !self.failed_reported {
            return Some(RawHealth::Failed {
                errors: stats.errors.load(Ordering::Relaxed),
                dropped,
                reason: stats.failure().unwrap_or_else(|| {
                    "the log stopped for a reason it did not record".to_string()
                }),
            });
        }
        let due = self.last_report_s.is_none_or(|t| now - t >= DROP_REPORT_S);
        (dropped > self.reported_dropped && due).then_some(RawHealth::Dropped { dropped })
    }

    /// The event `ev`, offered at `now`, was sent.
    pub fn sent(&mut self, ev: &RawHealth, now: f64) {
        self.last_report_s = Some(now);
        match ev {
            RawHealth::Dropped { dropped } => self.reported_dropped = *dropped,
            RawHealth::Failed { dropped, .. } => {
                self.failed_reported = true;
                self.reported_dropped = *dropped;
            }
        }
    }
}

#[cfg(test)]
#[allow(clippy::unwrap_used, clippy::expect_used)]
mod tests {
    use super::*;
    use std::sync::Mutex;
    use std::time::{SystemTime, UNIX_EPOCH};

    fn fixtures() -> PathBuf {
        PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../../tests/fixtures/rawlog")
    }

    fn scratch(name: &str) -> PathBuf {
        let stamp = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap()
            .as_nanos();
        let dir =
            std::env::temp_dir().join(format!("sp2-rawlog-{name}-{}-{stamp}", std::process::id()));
        fs::create_dir_all(&dir).unwrap();
        dir
    }

    fn config(base: PathBuf, segment_bytes: u64) -> RawLogConfig {
        RawLogConfig {
            base,
            first_segment: 0,
            segment_bytes,
            queue_bytes: QUEUE_BYTES,
            // The tests stamp records with `push_at`, so the clock is not read.
            now: Box::new(|| 0.0),
        }
    }

    /// Splits segment bytes into (link time, direction, payload) records, as `read_raw` does.
    fn parse(mut data: &[u8]) -> Vec<(f64, u8, Vec<u8>)> {
        let mut out = Vec::new();
        while data.len() >= HEADER_LEN {
            let t = f64::from_le_bytes(data[0..8].try_into().unwrap());
            let direction = data[8];
            let n = u32::from_le_bytes(data[9..13].try_into().unwrap()) as usize;
            let rest = &data[HEADER_LEN..];
            assert!(rest.len() >= n, "truncated record");
            out.push((t, direction, rest[..n].to_vec()));
            data = &rest[n..];
        }
        assert!(data.is_empty(), "trailing bytes after the last record");
        out
    }

    fn finish(tap: RawTap, log: RawLog) {
        drop(tap);
        assert!(
            log.join(Duration::from_secs(30)),
            "the raw log did not finish"
        );
    }

    #[test]
    fn record_layout_is_the_python_head() {
        let seg0 = fs::read(fixtures().join("link-golden.jsonl.raw.0")).unwrap();
        let mut expect = encode(0.25, DOWN, &[1, 2]);
        expect.extend(encode(0.5, UP, &[0xAA, 0xBB, 0xCC]));
        assert_eq!(seg0, expect);
        assert_eq!(
            fs::read(fixtures().join("link-golden.jsonl.raw.1")).unwrap(),
            encode(1.0, DOWN, &[])
        );
    }

    #[test]
    fn golden_rotation_matches_the_fixture() {
        let dir = scratch("golden");
        let base = dir.join("link-golden.jsonl.raw");
        let opened = Arc::new(Mutex::new(Vec::new()));
        let seen = Arc::clone(&opened);
        let (mut tap, log) = RawLog::start(
            config(base, 31),
            Box::new(move |n| seen.lock().unwrap().push(n)),
        )
        .unwrap();
        // 15 + 16 bytes fill a 31-byte segment exactly; the 13-byte record rotates.
        tap.push_at(0.25, DOWN, &[1, 2]);
        tap.push_at(0.5, UP, &[0xAA, 0xBB, 0xCC]);
        tap.push_at(1.0, DOWN, &[]);
        finish(tap, log);
        assert_eq!(*opened.lock().unwrap(), vec![0, 1]);
        for n in [0, 1] {
            let sealed =
                gunzip(&fs::read(dir.join(format!("link-golden.jsonl.raw.{n}.gz"))).unwrap())
                    .unwrap();
            let golden = fs::read(fixtures().join(format!("link-golden.jsonl.raw.{n}"))).unwrap();
            assert_eq!(sealed, golden, "segment {n}");
        }
        assert!(!dir.join("link-golden.jsonl.raw.1.part").exists());
        fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn rotation_keeps_whole_records_in_order() {
        let dir = scratch("rotate");
        let base = dir.join("link.jsonl.raw");
        let (mut tap, log) = RawLog::start(config(base.clone(), 100), Box::new(|_| {})).unwrap();
        let mut sent = Vec::new();
        for i in 0..200u32 {
            let payload: Vec<u8> = (0..(i % 37)).map(|k| (i + k) as u8).collect();
            let t = f64::from(i) * 0.001;
            let direction = if i % 3 == 0 { UP } else { DOWN };
            tap.push_at(t, direction, &payload);
            sent.push((t, direction, payload));
        }
        finish(tap, log);
        let mut got = Vec::new();
        let mut n = 0;
        while segment_path(&base, n, "gz").exists() {
            let data = gunzip(&fs::read(segment_path(&base, n, "gz")).unwrap()).unwrap();
            // The largest record is 13 + 36 bytes, so no segment passes the 100-byte limit.
            assert!(data.len() <= 100, "segment {n} is {} bytes", data.len());
            got.extend(parse(&data));
            n += 1;
        }
        assert_eq!(got, sent);
        assert!(n > 3, "expected several segments, got {n}");
        assert!(!dir.join("link.jsonl.raw.0.part").exists());
        fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn numbering_never_overwrites_a_segment_already_there() {
        let dir = scratch("numbering");
        let base = dir.join("link.jsonl.raw");
        fs::write(segment_path(&base, 0, "gz"), b"older").unwrap();
        fs::write(segment_path(&base, 1, ""), b"older plain").unwrap();
        let opened = Arc::new(Mutex::new(Vec::new()));
        let seen = Arc::clone(&opened);
        let (tap, log) = RawLog::start(
            config(base.clone(), SEGMENT_BYTES),
            Box::new(move |n| seen.lock().unwrap().push(n)),
        )
        .unwrap();
        finish(tap, log);
        assert_eq!(*opened.lock().unwrap(), vec![2]);
        assert_eq!(fs::read(segment_path(&base, 0, "gz")).unwrap(), b"older");
        assert_eq!(
            fs::read(segment_path(&base, 1, "")).unwrap(),
            b"older plain"
        );
        fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn seal_keeps_the_bytes_and_the_mtime() {
        let dir = scratch("seal");
        let part = dir.join("link.jsonl.raw.7.part");
        let data: Vec<u8> = (0..5000u32).map(|i| (i * 31 % 251) as u8).collect();
        fs::write(&part, &data).unwrap();
        let mtime = UNIX_EPOCH + Duration::from_secs(1_700_000_000);
        File::options()
            .write(true)
            .open(&part)
            .unwrap()
            .set_modified(mtime)
            .unwrap();
        seal(&part).unwrap();
        let gz = dir.join("link.jsonl.raw.7.gz");
        assert!(!part.exists());
        assert!(!dir.join("link.jsonl.raw.7.gz.part").exists());
        assert_eq!(gunzip(&fs::read(&gz).unwrap()).unwrap(), data);
        let got = fs::metadata(&gz).unwrap().modified().unwrap();
        assert_eq!(
            got.duration_since(UNIX_EPOCH).unwrap().as_secs(),
            1_700_000_000
        );
        fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn sweep_seals_only_parts_nobody_holds_and_that_have_bytes() {
        let dir = scratch("sweep");
        let orphan = dir.join("a.jsonl.raw.0.part");
        let empty = dir.join("a.jsonl.raw.1.part");
        let held = dir.join("a.jsonl.raw.2.part");
        let other = dir.join("notes.part");
        fs::write(&orphan, b"orphan bytes").unwrap();
        fs::write(&empty, b"").unwrap();
        fs::write(&held, b"live bytes").unwrap();
        fs::write(&other, b"not a segment").unwrap();
        let live = File::open(&held).unwrap();
        live.lock().unwrap();
        sweep(&dir);
        drop(live);
        assert_eq!(
            gunzip(&fs::read(dir.join("a.jsonl.raw.0.gz")).unwrap()).unwrap(),
            b"orphan bytes"
        );
        assert!(!orphan.exists());
        assert!(empty.exists() && !dir.join("a.jsonl.raw.1.gz").exists());
        assert!(held.exists() && !dir.join("a.jsonl.raw.2.gz").exists());
        assert!(other.exists());
        fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn open_segment_names_are_the_ones_sweep_takes() {
        assert!(is_open_segment_name("link.jsonl.raw.12.part"));
        assert!(!is_open_segment_name("link.jsonl.raw.12.gz.part"));
        assert!(!is_open_segment_name("link.jsonl.raw.12.gz"));
        assert!(!is_open_segment_name("notes.part"));
        assert!(!is_open_segment_name("link.jsonl.raw..part"));
    }

    #[test]
    fn a_stalled_writer_holds_at_most_the_byte_budget() {
        // No writer runs here, so the ring only fills: what it keeps is bounded by QUEUE_BYTES however much is pushed (#1352).
        let (producer, consumer) = RingBuffer::new(QUEUE_BYTES);
        let stats = Arc::new(RawStats::default());
        let mut tap = RawTap::new(producer, Box::new(|| 0.0), Arc::clone(&stats));
        let record = HEADER_LEN + MAX_PAYLOAD;
        let fits = QUEUE_BYTES / record;
        for _ in 0..20 {
            tap.push_at(0.0, DOWN, &vec![7u8; MAX_PAYLOAD]);
        }
        assert_eq!(consumer.slots(), fits * record);
        assert_eq!(stats.dropped.load(Ordering::Relaxed), 20 - fits as u64);
    }

    #[test]
    fn long_data_splits_and_empty_data_is_one_record() {
        let (producer, mut consumer) = RingBuffer::new(QUEUE_BYTES);
        let stats = Arc::new(RawStats::default());
        let mut tap = RawTap::new(producer, Box::new(|| 0.0), stats);
        tap.push_at(2.0, UP, &vec![1u8; MAX_PAYLOAD + 5]);
        tap.push_at(3.0, DOWN, &[]);
        let mut bytes = Vec::new();
        while let Ok(b) = consumer.pop() {
            bytes.push(b);
        }
        let lengths: Vec<usize> = parse(&bytes).iter().map(|rec| rec.2.len()).collect();
        assert_eq!(lengths, vec![MAX_PAYLOAD, 5, 0]);
    }

    #[test]
    fn a_record_with_no_link_time_is_kept_with_a_nan_time() {
        // An unreadable link clock costs the time, not the bytes: the record is written with a NaN time, as the Python
        // writer writes whatever its clock returns.
        let (producer, mut consumer) = RingBuffer::new(QUEUE_BYTES);
        let stats = Arc::new(RawStats::default());
        let mut tap = RawTap::new(producer, Box::new(|| f64::NAN), Arc::clone(&stats));
        tap.up(&[1, 2, 3]);
        assert_eq!(consumer.slots(), HEADER_LEN + 3);
        assert_eq!(stats.dropped.load(Ordering::Relaxed), 0);
        let mut bytes = Vec::new();
        while let Ok(b) = consumer.pop() {
            bytes.push(b);
        }
        let records = parse(&bytes);
        assert_eq!(records.len(), 1);
        assert!(records[0].0.is_nan());
        assert_eq!(records[0].1, UP);
        assert_eq!(records[0].2, vec![1, 2, 3]);
    }

    #[test]
    fn a_writer_pass_takes_one_chunk_not_the_whole_ring() {
        // A stalled disk holds the ring and one chunk, not the whole queue: a pass takes at most READ_CHUNK bytes (#1352).
        let (producer, mut consumer) = RingBuffer::new(QUEUE_BYTES);
        let stats = Arc::new(RawStats::default());
        let mut tap = RawTap::new(producer, Box::new(|| 0.0), stats);
        let record = HEADER_LEN + MAX_PAYLOAD;
        let fits = QUEUE_BYTES / record;
        for _ in 0..fits {
            tap.push_at(0.0, DOWN, &vec![7u8; MAX_PAYLOAD]);
        }
        let queued = consumer.slots();
        assert_eq!(queued, fits * record);
        let mut carry = Vec::new();
        assert_eq!(
            take_chunk(&mut consumer, &mut carry, READ_CHUNK),
            READ_CHUNK
        );
        assert_eq!(carry.len(), READ_CHUNK);
        assert_eq!(consumer.slots(), queued - READ_CHUNK);
    }

    #[test]
    fn records_larger_than_a_pass_are_written_whole() {
        // Each largest record is bigger than one pass takes (READ_CHUNK), so every one crosses a pass boundary.
        let dir = scratch("multipass");
        let base = dir.join("link.jsonl.raw");
        let (mut tap, log) =
            RawLog::start(config(base.clone(), SEGMENT_BYTES), Box::new(|_| {})).unwrap();
        let mut sent = Vec::new();
        for i in 0..5u8 {
            let payload = vec![i; MAX_PAYLOAD];
            tap.push_at(f64::from(i), UP, &payload);
            sent.push((f64::from(i), UP, payload));
        }
        finish(tap, log);
        let sealed = gunzip(&fs::read(segment_path(&base, 0, "gz")).unwrap()).unwrap();
        assert!(
            parse(&sealed) == sent,
            "a record that crossed a pass boundary was not written whole"
        );
        fs::remove_dir_all(&dir).unwrap();
    }

    /// Counts the allocations one thread makes while it is armed. Other threads of the test binary are not counted, so the
    /// count does not depend on them (a process-wide count is flaky, #1333).
    mod allocations {
        use std::alloc::{GlobalAlloc, Layout, System};
        use std::cell::Cell;

        thread_local! {
            static ARMED: Cell<bool> = const { Cell::new(false) };
            static COUNT: Cell<usize> = const { Cell::new(0) };
        }

        struct Counting;

        #[global_allocator]
        static GLOBAL: Counting = Counting;

        fn note() {
            ARMED.with(|armed| {
                if armed.get() {
                    COUNT.with(|count| count.set(count.get() + 1));
                }
            });
        }

        // SAFETY: every method forwards its arguments unchanged to `System`, which upholds the `GlobalAlloc` contract.
        unsafe impl GlobalAlloc for Counting {
            unsafe fn alloc(&self, layout: Layout) -> *mut u8 {
                note();
                unsafe { System.alloc(layout) }
            }
            unsafe fn dealloc(&self, ptr: *mut u8, layout: Layout) {
                unsafe { System.dealloc(ptr, layout) }
            }
            unsafe fn realloc(&self, ptr: *mut u8, layout: Layout, new_size: usize) -> *mut u8 {
                note();
                unsafe { System.realloc(ptr, layout, new_size) }
            }
        }

        /// Starts counting this thread's allocations from zero.
        pub fn arm() {
            COUNT.with(|count| count.set(0));
            ARMED.with(|armed| armed.set(true));
        }

        /// Stops counting and returns the allocations this thread made since [`arm`].
        pub fn disarm() -> usize {
            ARMED.with(|armed| armed.set(false));
            COUNT.with(Cell::get)
        }
    }

    #[test]
    fn a_push_allocates_nothing() {
        let (producer, mut consumer) = RingBuffer::new(QUEUE_BYTES);
        let stats = Arc::new(RawStats::default());
        let mut tap = RawTap::new(producer, Box::new(|| 1.5), Arc::clone(&stats));
        let small = vec![9u8; 512];
        let largest = vec![9u8; MAX_PAYLOAD];
        let mut drained = 0usize;
        allocations::arm();
        for _ in 0..1000 {
            tap.down(&small);
            while consumer.pop().is_ok() {
                drained += 1;
            }
        }
        // The largest record, pushed until the ring is full: the pushes that do not fit are dropped, and that allocates nothing.
        for _ in 0..16 {
            tap.down(&largest);
        }
        let allocs = allocations::disarm();
        assert!(drained > 0);
        assert!(
            stats.dropped.load(Ordering::Relaxed) > 0,
            "the full ring should have dropped records"
        );
        assert_eq!(
            allocs, 0,
            "a push allocated {allocs} times on the producer thread"
        );
    }

    #[test]
    fn warn_survives_a_failed_write() {
        struct Closed;
        impl Write for Closed {
            fn write(&mut self, _: &[u8]) -> io::Result<usize> {
                Err(io::Error::other("stderr is closed"))
            }
            fn flush(&mut self) -> io::Result<()> {
                Ok(())
            }
        }
        warn_to(&mut Closed, "a diagnostic that cannot be written");
    }

    #[test]
    fn quiet_watch_reports_a_silence_once_and_its_clearing() {
        let mut w = QuietWatch::new(QUIET_LIMIT_S);
        assert_eq!(w.observe(true, 0, 0.0), None);
        assert_eq!(w.observe(true, 0, 59.0), None);
        assert_eq!(
            w.observe(true, 0, 60.5),
            Some(QuietEvent::Silent { for_s: 60.5 })
        );
        assert_eq!(w.observe(true, 0, 61.0), None);
        assert_eq!(w.observe(true, 10, 62.0), Some(QuietEvent::Cleared));
        assert_eq!(
            w.observe(true, 10, 200.0),
            Some(QuietEvent::Silent { for_s: 138.0 })
        );
        assert_eq!(w.observe(false, 10, 201.0), Some(QuietEvent::Cleared));
        assert_eq!(w.observe(true, 10, 202.0), None);
        assert_eq!(
            w.observe(true, 10, 262.5),
            Some(QuietEvent::Silent { for_s: 60.5 })
        );
    }

    #[test]
    fn the_replay_fixture_round_trips_through_the_writer() {
        // Real wire frames (tests/test_rawlog_golden.py decodes the same bytes with `linklog.replay`): the writer must
        // reproduce them byte for byte.
        let golden = fs::read(fixtures().join("link-replay.jsonl.raw.0")).unwrap();
        let dir = scratch("replay");
        let base = dir.join("link-replay.jsonl.raw");
        let (mut tap, log) =
            RawLog::start(config(base.clone(), SEGMENT_BYTES), Box::new(|_| {})).unwrap();
        for (t, direction, payload) in parse(&golden) {
            tap.push_at(t, direction, &payload);
        }
        finish(tap, log);
        let sealed = gunzip(&fs::read(segment_path(&base, 0, "gz")).unwrap()).unwrap();
        assert_eq!(sealed, golden);
        fs::remove_dir_all(&dir).unwrap();
    }

    fn anchor(segment: u64) -> RawAnchor {
        RawAnchor {
            segment,
            t: segment as f64,
            wall: 1.7e9 + segment as f64,
            mono: segment as f64,
            scale: 1.0,
        }
    }

    #[test]
    fn the_anchor_log_gives_a_reader_the_segments_from_where_it_stands() {
        let log = AnchorLog::default();
        let mut out = Vec::new();
        log.since(0, &mut out);
        assert!(out.is_empty());
        for n in 0..5 {
            log.push(anchor(n));
        }
        log.since(0, &mut out);
        assert_eq!(
            out.iter().map(|a| a.segment).collect::<Vec<_>>(),
            [0, 1, 2, 3, 4]
        );
        log.since(3, &mut out);
        assert_eq!(out.iter().map(|a| a.segment).collect::<Vec<_>>(), [3, 4]);
        log.since(5, &mut out);
        assert!(out.is_empty(), "a reader that has heard them all gets none");
        assert_eq!(log.dropped(), 0);
    }

    #[test]
    fn the_anchor_log_drops_the_oldest_at_its_cap_and_counts_each() {
        let log = AnchorLog::default();
        let extra = 7u64;
        for n in 0..ANCHOR_CAP as u64 + extra {
            log.push(anchor(n));
        }
        assert_eq!(log.dropped(), extra);
        let mut out = Vec::new();
        log.since(0, &mut out);
        assert_eq!(out.len(), ANCHOR_CAP);
        assert_eq!(out[0].segment, extra, "the oldest went first");
        assert_eq!(out[ANCHOR_CAP - 1].segment, ANCHOR_CAP as u64 + extra - 1);
    }

    fn stats_with(dropped: u64) -> RawStats {
        let stats = RawStats::default();
        stats.dropped.store(dropped, Ordering::Relaxed);
        stats
    }

    #[test]
    fn health_watch_reports_a_growing_drop_count_at_most_once_a_second() {
        let stats = stats_with(0);
        let mut watch = HealthWatch::default();
        assert_eq!(
            watch.observe(&stats, 0.0),
            None,
            "nothing dropped, nothing to report"
        );
        stats.dropped.store(3, Ordering::Relaxed);
        let first = watch
            .observe(&stats, 10.0)
            .expect("the first drop is reported at once");
        assert_eq!(first, RawHealth::Dropped { dropped: 3 });
        watch.sent(&first, 10.0);
        assert_eq!(watch.observe(&stats, 10.5), None, "no growth, nothing new");
        stats.dropped.store(9, Ordering::Relaxed);
        assert_eq!(
            watch.observe(&stats, 10.5),
            None,
            "growth inside the period waits"
        );
        assert_eq!(
            watch.observe(&stats, 11.0),
            Some(RawHealth::Dropped { dropped: 9 }),
            "and goes out with the running total once the period is up"
        );
    }

    #[test]
    fn health_watch_offers_a_report_again_until_it_was_sent() {
        let stats = stats_with(2);
        let mut watch = HealthWatch::default();
        let ev = watch.observe(&stats, 1.0).unwrap();
        // The event ring was full: not sent, so the next look offers it again, unchanged.
        assert_eq!(watch.observe(&stats, 1.0), Some(ev.clone()));
        watch.sent(&ev, 1.1);
        assert_eq!(watch.observe(&stats, 5.0), None);
    }

    #[test]
    fn health_watch_reports_a_failed_log_once_with_its_reason() {
        let stats = stats_with(5);
        stats.record_failure(&io::Error::other("disk gone"));
        stats.record_failure(&io::Error::other("a later error"));
        stats.errors.store(2, Ordering::Relaxed);
        stats.failed.store(true, Ordering::Release);
        let mut watch = HealthWatch::default();
        let ev = watch.observe(&stats, 1.0).unwrap();
        assert_eq!(
            ev,
            RawHealth::Failed {
                errors: 2,
                dropped: 5,
                reason: "disk gone".to_string()
            },
            "the first error is the reason"
        );
        watch.sent(&ev, 1.0);
        assert_eq!(
            watch.observe(&stats, 1.5),
            None,
            "the failure is reported once"
        );
        stats.dropped.store(8, Ordering::Relaxed);
        assert_eq!(
            watch.observe(&stats, 2.0),
            Some(RawHealth::Dropped { dropped: 8 }),
            "what it drops after that is still counted"
        );
    }
}
