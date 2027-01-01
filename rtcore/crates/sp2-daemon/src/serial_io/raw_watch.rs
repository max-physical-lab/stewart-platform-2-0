//! The watches over the raw log (`crate::rawlog`) and the IPC events they report.

use std::sync::Arc;
use std::sync::atomic::Ordering;

use crate::event_tx::EventTx;
use crate::protocol::IpcEvent;
use crate::rawlog::{HealthWatch, QuietEvent, QuietWatch, RawHealth, RawStats};

/// The watches over the raw log, fed by the serial thread: a log that stops growing while the link is up is reported once,
/// and its end once (`QuietWatch`, #1319); the records it drops and a write that stopped it are reported (`HealthWatch`,
/// #1445). The reports are IPC events.
pub(super) struct RawWatch {
    pub(super) watch: QuietWatch,
    pub(super) health: HealthWatch,
    pub(super) stats: Arc<RawStats>,
}

impl RawWatch {
    pub(super) fn observe(&mut self, link_up: bool, now: f64, events: &mut EventTx<IpcEvent>) {
        let bytes = self.stats.appended_bytes.load(Ordering::Relaxed);
        let quiet = match self.watch.observe(link_up, bytes, now) {
            Some(QuietEvent::Silent { for_s }) => Some(IpcEvent::RawSilent { for_s }),
            Some(QuietEvent::Cleared) => Some(IpcEvent::RawResumed),
            None => None,
        };
        if let Some(ev) = quiet {
            let _ = events.push(ev);
        }
        self.observe_health(now, events);
    }

    /// Reports the log's drops and failure. An event the ring has no room for is offered again on the next look: a wait, so it is offered
    /// without a count (`EventTx::offer`), unlike the quiet report, which is not offered again.
    pub(super) fn observe_health(&mut self, now: f64, events: &mut EventTx<IpcEvent>) {
        let Some(ev) = self.health.observe(&self.stats, now) else {
            return;
        };
        let wire = match &ev {
            RawHealth::Dropped { dropped } => IpcEvent::RawDropped { dropped: *dropped },
            RawHealth::Failed {
                errors,
                dropped,
                reason,
            } => IpcEvent::RawFailed {
                errors: *errors,
                dropped: *dropped,
                reason: reason.clone(),
            },
        };
        if events.offer(wire).is_ok() {
            self.health.sent(&ev, now);
        }
    }
}
