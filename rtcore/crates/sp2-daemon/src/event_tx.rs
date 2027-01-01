//! The producing end of an event ring, counting every event the ring had no room for (#1458, rule 13: no silent loss). The serial
//! thread, the rt thread and the link watch push their one-shot events (`LinkState`, `Reply`, `BoardFault`, ...) through it; the IPC
//! thread tells the client the running total, so a lost event leaves a trace.

use std::sync::Arc;
use std::sync::atomic::{AtomicU64, Ordering};

use rtrb::{Producer, PushError};

/// A ring's producer plus the counter of what it refused. Several producers may share one counter: it is the daemon's total of
/// events lost to a full ring.
pub struct EventTx<T> {
    tx: Producer<T>,
    refused: Arc<AtomicU64>,
}

impl<T> EventTx<T> {
    pub fn new(tx: Producer<T>, refused: Arc<AtomicU64>) -> Self {
        Self { tx, refused }
    }

    /// Offers `event` to the ring and keeps no count of a refusal: for a caller that keeps the event and offers it again (a wait, not a loss).
    pub fn offer(&mut self, event: T) -> Result<(), PushError<T>> {
        self.tx.push(event)
    }

    /// Offers `event` to the ring. A full ring refuses it: it is handed back, and counted.
    pub fn push(&mut self, event: T) -> Result<(), PushError<T>> {
        let pushed = self.tx.push(event);
        if pushed.is_err() {
            self.refused.fetch_add(1, Ordering::Relaxed);
        }
        pushed
    }
}

#[cfg(all(test, machine = "stewart"))]
#[allow(clippy::unwrap_used)]
mod tests {
    use std::sync::atomic::Ordering;

    use rtrb::RingBuffer;

    use super::*;

    fn tx(slots: usize, refused: &Arc<AtomicU64>) -> (EventTx<u32>, rtrb::Consumer<u32>) {
        let (p, c) = RingBuffer::new(slots);
        (EventTx::new(p, Arc::clone(refused)), c)
    }

    #[test]
    fn an_event_a_full_ring_refuses_is_handed_back_and_counted() {
        let refused = Arc::new(AtomicU64::new(0));
        let (mut tx, mut rx) = tx(2, &refused);
        assert!(tx.push(1).is_ok() && tx.push(2).is_ok());
        for n in 3..=5 {
            assert!(
                matches!(tx.push(n), Err(PushError::Full(v)) if v == n),
                "event {n} must come back to the producer"
            );
        }
        assert_eq!(
            refused.load(Ordering::Relaxed),
            3,
            "three events found the ring full"
        );
        assert_eq!(
            (rx.pop().unwrap(), rx.pop().unwrap()),
            (1, 2),
            "what the ring took is untouched, in order"
        );
    }

    #[test]
    fn events_the_ring_takes_are_not_counted() {
        let refused = Arc::new(AtomicU64::new(0));
        let (mut tx, mut rx) = tx(4, &refused);
        for n in 0..4 {
            tx.push(n).unwrap();
        }
        assert_eq!(refused.load(Ordering::Relaxed), 0);
        while rx.pop().is_ok() {}
        tx.push(9).unwrap();
        assert_eq!(
            refused.load(Ordering::Relaxed),
            0,
            "room again: taken, not counted"
        );
    }

    #[test]
    fn producers_that_share_a_counter_add_up_into_one_total() {
        let refused = Arc::new(AtomicU64::new(0));
        let (mut a, _ra) = tx(1, &refused);
        let (mut b, _rb) = tx(1, &refused);
        a.push(1).unwrap();
        b.push(1).unwrap();
        assert!(a.push(2).is_err() && b.push(2).is_err() && b.push(3).is_err());
        assert_eq!(refused.load(Ordering::Relaxed), 3);
    }
}
