//! The link reader's history, recorded by the reader and drained by the link watch (#1272): every pass of its loop and its loop's exit,
//! and the phase it is in now. The reader only pushes onto a ring and stores its phase, so the watch can measure every gap exactly.

use std::cell::RefCell;
use std::sync::Arc;
use std::sync::atomic::{AtomicBool, AtomicU8, Ordering};

use rtrb::{Consumer, Producer, RingBuffer};

/// The history the ring holds: about a minute of the reader's passes at 1 kHz, so only a watch left undrained that long overflows it.
const RING: usize = 1 << 16;

/// Where the reader was when it last entered a phase of its loop.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
#[repr(u8)]
pub enum Phase {
    /// The reader has entered no phase yet: its start, before its first pass.
    Loop = 0,
    /// Writing the outbound frames to the board.
    Flush = 1,
    /// Waiting for the board's bytes (`poll_read`).
    Poll = 2,
    /// Handling the bytes that came, and the rest of the pass.
    Read = 3,
}

impl Phase {
    fn from_code(code: u8) -> Self {
        match code {
            1 => Self::Flush,
            2 => Self::Poll,
            3 => Self::Read,
            _ => Self::Loop,
        }
    }

    /// The phase's name in the event.
    pub fn name(self) -> &'static str {
        match self {
            Self::Loop => "loop",
            Self::Flush => "flush",
            Self::Poll => "poll",
            Self::Read => "read",
        }
    }
}

/// One entry of the reader's history: a pass that began at `at`, or its loop's exit at `at`.
#[derive(Clone, Copy, Debug, PartialEq)]
pub enum Event {
    Pass { at: f64 },
    Exit { at: f64 },
}

/// What the two halves share: the phase the reader is in now, and whether the ring overflowed since the watch last drained it.
struct Shared {
    phase: AtomicU8,
    overflowed: AtomicBool,
}

/// The reader's half: its loop records every pass, and its exit, here, and enters its phases. Only the reader's thread records, so the
/// `RefCell` never borrows twice.
pub struct Beat {
    events: RefCell<Producer<Event>>,
    shared: Arc<Shared>,
}

impl Beat {
    /// A pass of the loop began at `at`. The reader reads its clock just before this call, so a reader preempted between the two is seen
    /// late: its silence then starts at `at`, which may lie before the look that drains it.
    pub fn pass(&self, at: f64) {
        self.record(Event::Pass { at });
    }

    /// The reader entered `phase` of its loop.
    pub fn enter(&self, phase: Phase) {
        self.shared.phase.store(phase as u8, Ordering::Relaxed);
    }

    /// The loop returned at `at`: the history ends, and a silence it was in ends with it.
    pub fn exit(&self, at: f64) {
        self.record(Event::Exit { at });
    }

    fn record(&self, event: Event) {
        if self.events.borrow_mut().push(event).is_err() {
            self.shared.overflowed.store(true, Ordering::Relaxed);
        }
    }
}

/// The watch's half: its thread drains the reader's history, and reads the phase, from here.
pub struct Stream {
    events: Consumer<Event>,
    shared: Arc<Shared>,
}

impl Stream {
    /// Moves the events recorded since the last drain into `out`, oldest first.
    pub fn drain_into(&mut self, out: &mut Vec<Event>) {
        while let Ok(event) = self.events.pop() {
            out.push(event);
        }
    }

    /// Whether the ring overflowed since the last call: the history then has a hole, and nothing is measured across it.
    pub fn take_overflowed(&self) -> bool {
        self.shared.overflowed.swap(false, Ordering::Relaxed)
    }

    /// The phase the reader is in now.
    pub fn phase(&self) -> Phase {
        Phase::from_code(self.shared.phase.load(Ordering::Relaxed))
    }
}

/// The two halves of the reader's history: the reader's and the watch's.
pub fn channel() -> (Beat, Stream) {
    let (tx, rx) = RingBuffer::new(RING);
    let shared = Arc::new(Shared {
        phase: AtomicU8::new(Phase::Loop as u8),
        overflowed: AtomicBool::new(false),
    });
    (
        Beat {
            events: RefCell::new(tx),
            shared: Arc::clone(&shared),
        },
        Stream { events: rx, shared },
    )
}

#[cfg(test)]
#[allow(clippy::unwrap_used, clippy::expect_used, clippy::panic)]
mod tests {
    use super::*;

    /// The reader's clock at `ms` milliseconds.
    fn at(ms: u32) -> f64 {
        f64::from(ms) / 1e3
    }

    #[test]
    fn the_reader_records_each_pass_and_its_exit_in_order_and_the_watch_sees_its_phase() {
        let (beat, mut stream) = channel();
        beat.pass(at(1500));
        beat.enter(Phase::Flush);
        beat.pass(at(1600));
        beat.enter(Phase::Poll);
        assert_eq!(stream.phase(), Phase::Poll);
        beat.exit(at(1700));
        let mut got = Vec::new();
        stream.drain_into(&mut got);
        assert_eq!(
            got,
            [
                Event::Pass { at: at(1500) },
                Event::Pass { at: at(1600) },
                Event::Exit { at: at(1700) },
            ]
        );
    }

    #[test]
    fn a_history_one_entry_past_its_ring_overflows_once_and_the_flag_is_taken_once() {
        let (beat, stream) = channel();
        for _ in 0..=RING {
            beat.pass(0.0);
        }
        assert!(stream.take_overflowed());
        assert!(!stream.take_overflowed());
    }
}
