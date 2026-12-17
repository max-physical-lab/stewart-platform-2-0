//! The raw link log: every byte that crosses the serial link, stamped with the link time it crossed at, written as the
//! segment files `host/link/linklog.py` reads back (`read_raw`, `segments`, `sweep`).
//!
//! The serial thread pushes records into a bounded ring and never waits on the disk. The writer thread appends them to
//! `<base>.<n>.part`, holding its lock. At rotation the finished segment goes to the sealer thread, which compresses it to
//! `<base>.<n>.gz` (gzip level 1), reads that back and compares it, keeps the mtime, renames it into place and removes the
//! `.part`. A full ring drops the record and counts it. A failed write stops the log: every later record is counted as
//! dropped, as in `linklog.py`.

use std::fs::{self, File, OpenOptions};
use std::io::{self, Read, Write};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::{Arc, mpsc};
use std::thread::{self, JoinHandle};
use std::time::{Duration, Instant};

use flate2::Compression;
use flate2::read::GzDecoder;
use flate2::write::GzEncoder;
use rtrb::{Consumer, Producer, RingBuffer};

/// Bytes of a record header: `<dBI` (link time as f64, direction as u8, payload length as u32), little-endian.
pub const HEADER_LEN: usize = 13;
/// Host to board (`linklog.py` DOWN).
pub const DOWN: u8 = 0;
/// Board to host (`linklog.py` UP).
pub const UP: u8 = 1;
/// Rotation size (`linklog.py` SEGMENT).
pub const SEGMENT_BYTES: u64 = 32 << 20;
/// Records the ring holds before a push is dropped (`linklog.py` QUEUE).
pub const QUEUE_RECORDS: usize = 8192;
/// Silence after which a log with the link up counts as quiet (see [`QuietWatch`]).
pub const QUIET_LIMIT_S: f64 = 60.0;

/// Records the writer takes from the ring per batch (`linklog.py` BATCH).
const BATCH_RECORDS: usize = 512;
/// Bytes queued before the writer writes them out.
const FLUSH_BYTES: usize = 1 << 20;
/// Longest payload in one record; longer data is split into records with the same link time.
const MAX_PAYLOAD: usize = 1 << 20;
/// Sleep of the writer when the ring is empty.
const IDLE: Duration = Duration::from_millis(5);
/// gzip level of sealed segments (`linklog.py` seal default).
const GZIP_LEVEL: u32 = 1;

/// Link time as `host/link/linkio.py`'s `Clock` gives it on the real machine: `link0 + (monotonic − wall0) · scale`,
/// where `wall0` is the monotonic reading when the hub made its clock.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct LinkClock {
    pub link0: f64,
    pub wall0: f64,
    pub scale: f64,
}

impl LinkClock {
    /// Link time at the monotonic reading `mono` (seconds).
    pub fn at(&self, mono: f64) -> f64 {
        self.link0 + (mono - self.wall0) * self.scale
    }

    /// Link time now.
    pub fn now(&self) -> f64 {
        self.at(monotonic_s())
    }
}

/// Seconds on the clock CPython's `time.monotonic()` reads. On macOS that is `CLOCK_MONOTONIC_RAW`; `CLOCK_MONOTONIC`
/// runs a constant 4.244 s away from it (measured 12-17), so a record stamped from it would not line up with the hub's
/// event log. NaN only if the kernel refuses a valid clock id, which it does not.
pub fn monotonic_s() -> f64 {
    let mut ts = libc::timespec {
        tv_sec: 0,
        tv_nsec: 0,
    };
    // SAFETY: `ts` is a valid, writable timespec for the duration of the call, and CLOCK_MONOTONIC_RAW is a supported
    // clock id on macOS and Linux.
    let rc = unsafe { libc::clock_gettime(libc::CLOCK_MONOTONIC_RAW, &mut ts) };
    if rc != 0 {
        return f64::NAN;
    }
    ts.tv_sec as f64 + ts.tv_nsec as f64 * 1e-9
}

/// One record, byte for byte `linklog.py`'s `HEAD.pack(t, direction, len(payload)) + payload`.
pub fn encode(t: f64, direction: u8, payload: &[u8]) -> Vec<u8> {
    debug_assert!(payload.len() <= MAX_PAYLOAD);
    let mut rec = Vec::with_capacity(HEADER_LEN + payload.len());
    rec.extend_from_slice(&t.to_le_bytes());
    rec.push(direction);
    rec.extend_from_slice(&(payload.len() as u32).to_le_bytes());
    rec.extend_from_slice(payload);
    rec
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
}

/// The serial thread's end of the log. Pushing never waits: a full ring drops the record.
pub struct RawTap {
    producer: Producer<Vec<u8>>,
    clock: LinkClock,
    stats: Arc<RawStats>,
}

impl RawTap {
    /// Bytes the board sent us, stamped with the link time now.
    pub fn up(&mut self, data: &[u8]) {
        let t = self.clock.now();
        self.push_at(t, UP, data);
    }

    /// Bytes we sent the board, stamped with the link time now.
    pub fn down(&mut self, data: &[u8]) {
        let t = self.clock.now();
        self.push_at(t, DOWN, data);
    }

    /// A record with link time `t`. Empty data is one empty record, as in `linklog.py`; longer data than `MAX_PAYLOAD`
    /// becomes several records with the same `t`.
    pub fn push_at(&mut self, t: f64, direction: u8, data: &[u8]) {
        if data.is_empty() {
            self.enqueue(encode(t, direction, &[]));
        }
        for piece in data.chunks(MAX_PAYLOAD) {
            self.enqueue(encode(t, direction, piece));
        }
    }

    fn enqueue(&mut self, rec: Vec<u8>) {
        if self.producer.push(rec).is_err() {
            self.stats.dropped.fetch_add(1, Ordering::Relaxed);
        }
    }
}

/// What [`RawLog::start`] needs.
pub struct RawLogConfig {
    /// Segments are `<base>.<n>`: `.part` while open, `.gz` once sealed.
    pub base: PathBuf,
    /// The first number to try. The caller counts the segments that already exist, twins included.
    pub first_segment: u64,
    pub segment_bytes: u64,
    pub queue_records: usize,
    pub clock: LinkClock,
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
        if cfg.queue_records == 0 || cfg.segment_bytes == 0 {
            return Err(io::Error::new(
                io::ErrorKind::InvalidInput,
                "raw log: queue and segment sizes must be non-zero",
            ));
        }
        let dir = parent_dir(&cfg.base).to_path_buf();
        fs::create_dir_all(&dir)?;
        let stats = Arc::new(RawStats::default());
        let (sealer_tx, sealer_rx) = mpsc::channel();
        let sealer = thread::Builder::new()
            .name("raw-seal".to_string())
            .spawn(move || run_sealer(&dir, sealer_rx))?;
        let mut writer = Writer {
            base: cfg.base,
            next: cfg.first_segment,
            segment_bytes: cfg.segment_bytes,
            open: None,
            pending: Vec::new(),
            pending_records: 0,
            sealer: sealer_tx,
            stats: Arc::clone(&stats),
            opened,
        };
        writer.open_next()?;
        let (producer, consumer) = RingBuffer::new(cfg.queue_records);
        let handle = thread::Builder::new()
            .name("raw-log".to_string())
            .spawn(move || run_writer(consumer, writer, sealer))?;
        let tap = RawTap {
            producer,
            clock: cfg.clock,
            stats: Arc::clone(&stats),
        };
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
        self.stats.errors.fetch_add(1, Ordering::Relaxed);
        self.stats.dropped.fetch_add(records, Ordering::Relaxed);
        self.stats.failed.store(true, Ordering::Release);
        eprintln!(
            "sp2-daemon raw log: cannot write a segment: {e}; the log has stopped and counts what it drops"
        );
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

fn run_writer(mut consumer: Consumer<Vec<u8>>, mut writer: Writer, sealer: JoinHandle<()>) {
    loop {
        // Read the producer's state before draining: once it is gone, what it pushed is all there is.
        let gone = consumer.is_abandoned();
        let mut taken = 0;
        while taken < BATCH_RECORDS {
            let Ok(rec) = consumer.pop() else {
                break;
            };
            writer.append(&rec);
            taken += 1;
        }
        writer.flush();
        if taken == 0 {
            if gone {
                break;
            }
            thread::sleep(IDLE);
        }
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
            eprintln!(
                "sp2-daemon raw log: cannot seal {}: {e}; it stays a .part and the next start's sweep seals it",
                part.display()
            );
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

/// Seals the segments a dead writer left open in `dir` (`linklog.py` `sweep`): each `<base>.raw.<n>.part` that no one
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
            eprintln!(
                "sp2-daemon raw log: cannot seal {}: {e}; it stays a .part",
                part.display()
            );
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

    fn clock() -> LinkClock {
        LinkClock {
            link0: 0.0,
            wall0: 0.0,
            scale: 1.0,
        }
    }

    fn config(base: PathBuf, segment_bytes: u64) -> RawLogConfig {
        RawLogConfig {
            base,
            first_segment: 0,
            segment_bytes,
            queue_records: QUEUE_RECORDS,
            clock: clock(),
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
    fn a_full_ring_drops_and_counts() {
        let (producer, _consumer) = RingBuffer::new(2);
        let stats = Arc::new(RawStats::default());
        let mut tap = RawTap {
            producer,
            clock: clock(),
            stats: Arc::clone(&stats),
        };
        for _ in 0..5 {
            tap.push_at(0.0, DOWN, &[7]);
        }
        assert_eq!(stats.dropped.load(Ordering::Relaxed), 3);
    }

    #[test]
    fn long_data_splits_and_empty_data_is_one_record() {
        let (producer, mut consumer) = RingBuffer::new(4);
        let stats = Arc::new(RawStats::default());
        let mut tap = RawTap {
            producer,
            clock: clock(),
            stats,
        };
        tap.push_at(2.0, UP, &vec![1u8; MAX_PAYLOAD + 5]);
        tap.push_at(3.0, DOWN, &[]);
        let lengths: Vec<usize> = std::iter::from_fn(|| consumer.pop().ok())
            .map(|rec| parse(&rec)[0].2.len())
            .collect();
        assert_eq!(lengths, vec![MAX_PAYLOAD, 5, 0]);
    }

    #[test]
    fn link_time_is_link0_plus_scaled_monotonic() {
        let link = LinkClock {
            link0: 5.0,
            wall0: 100.0,
            scale: 2.0,
        };
        assert_eq!(link.at(100.0), 5.0);
        assert_eq!(link.at(102.0), 9.0);
        let a = monotonic_s();
        let b = monotonic_s();
        assert!(a > 0.0 && b >= a);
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
}
