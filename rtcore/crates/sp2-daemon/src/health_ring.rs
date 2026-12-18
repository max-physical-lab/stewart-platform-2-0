//! A bounded hand-off that drops its OLDEST entry when full, counting every eviction (#1346, #1420). The G474's HEALTH frames use it (lib.rs):
//! the host needs the newest state, and each frame the ring keeps still carries its receipt (protocol.rs `HealthEvent::rx_s`), so a backlog
//! reads as old as it waited.

use std::collections::VecDeque;
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::{Mutex, MutexGuard};

/// The HEALTH ring's slots: 6.4 s of the G474's 10 Hz HEALTH at a stalled consumer.
pub const HEALTH_SLOTS: usize = 64;

/// A FIFO of at most `slots` entries, shared by the serial thread (push) and the IPC thread (pop). A push onto a full ring evicts the oldest
/// entry first and counts the eviction; nothing is queued past `slots`.
pub struct DropOldestRing<T> {
    entries: Mutex<VecDeque<T>>,
    slots: usize,
    dropped: AtomicU64,
}

impl<T> DropOldestRing<T> {
    pub fn new(slots: usize) -> Self {
        debug_assert!(slots > 0, "a ring needs at least one slot");
        Self {
            entries: Mutex::new(VecDeque::with_capacity(slots)),
            slots,
            dropped: AtomicU64::new(0),
        }
    }

    /// Queues `entry`, evicting the oldest entry first when the ring is full.
    pub fn push(&self, entry: T) {
        let mut entries = self.lock();
        if entries.len() >= self.slots {
            entries.pop_front();
            self.dropped.fetch_add(1, Ordering::Relaxed);
        }
        entries.push_back(entry);
    }

    /// The oldest entry still held, if any.
    pub fn pop(&self) -> Option<T> {
        self.lock().pop_front()
    }

    /// Entries evicted since the ring was made.
    pub fn dropped(&self) -> u64 {
        self.dropped.load(Ordering::Relaxed)
    }

    /// Every operation holds the lock for one push or pop, so a poisoned lock still guards a whole queue: it is taken as it is.
    fn lock(&self) -> MutexGuard<'_, VecDeque<T>> {
        self.entries
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner())
    }
}

#[cfg(test)]
mod tests {
    use super::DropOldestRing;

    #[test]
    fn a_full_ring_evicts_its_oldest_entry_and_counts_it() {
        let ring = DropOldestRing::new(4);
        for i in 0..7 {
            ring.push(i);
        }
        assert_eq!(ring.dropped(), 3);
        let held: Vec<i32> = std::iter::from_fn(|| ring.pop()).collect();
        assert_eq!(held, [3, 4, 5, 6], "the newest four are kept, oldest first");
    }

    #[test]
    fn a_ring_with_room_keeps_every_entry_in_order() {
        let ring = DropOldestRing::new(4);
        for i in 0..4 {
            ring.push(i);
        }
        assert_eq!(ring.dropped(), 0);
        let held: Vec<i32> = std::iter::from_fn(|| ring.pop()).collect();
        assert_eq!(held, [0, 1, 2, 3]);
        assert_eq!(ring.pop(), None);
    }
}
