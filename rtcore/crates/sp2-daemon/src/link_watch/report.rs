//! The link watch's reports, as the IPC events the host reads.

use crate::process_usage::Counters;
use crate::protocol::IpcEvent;
use crate::reader_history::Phase;

/// The name the host counts the link reader's silences by (`host/analysis/linkstall.py` READER).
pub const READER: &str = "real-link";
/// And the TARGETs' written with the board on (`host/analysis/linkstall.py` TARGET; the beat host/link/linkcore.py `beats` gave StallWatch).
pub const TARGET: &str = "target";

/// What the watch reports: a silence of HOLD_S (the picture is asked for), a silence still going at OPEN_S (`open`), or a silence closed.
#[derive(Clone, Copy, Debug, PartialEq)]
pub enum Report {
    Hold {
        phase: Phase,
    },
    Stall {
        ms: f64,
        open: bool,
        blind_ms: f64,
        counters: Counters,
        phase: Option<Phase>,
    },
}

impl Report {
    /// The event of this report of `thread`'s silence (READER or TARGET).
    pub(super) fn event(self, thread: &str) -> IpcEvent {
        match self {
            Self::Hold { phase } => IpcEvent::ThreadHold {
                thread: thread.to_string(),
                phase: phase.name().to_string(),
            },
            Self::Stall {
                ms,
                open,
                blind_ms,
                counters,
                phase,
            } => IpcEvent::ThreadStall {
                thread: thread.to_string(),
                ms,
                open,
                blind_ms,
                majflt: counters.majflt,
                csw: counters.csw,
                core_wait_ms: counters.core_wait_ms,
                phase: phase.map(|p| p.name().to_string()),
            },
        }
    }
}
