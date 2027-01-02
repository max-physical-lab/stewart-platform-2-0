use std::io::Write;
use std::sync::{Mutex, MutexGuard, mpsc};
use std::thread;
use std::time::Duration;

/// One daemon at a time: each starts four threads, and run in parallel these tests failed with EAGAIN from a thread spawn (job 27663:
/// `run_daemon` returned it before the socket was bound, so every connect in the window was refused). Run alone, they pass (job 27662).
pub(crate) static DAEMON_TURN: Mutex<()> = Mutex::new(());

/// How long one test may hold its turn before the binary gives up on it (#1394). The slowest test takes 13.5 s alone (job 34288, the rest
/// under 5 s); a whole run once sat 2 h 20 min at 0 % CPU (job 28887) because nothing bounded it. 120 s leaves the loaded-Mac waits of
/// `max-physical-lab/stewart-platform-2-0#1369` room and still ends a wedge in minutes.
pub(crate) const TURN_BUDGET: Duration = Duration::from_secs(120);

/// The sp2-daemon child processes a test spawned (`BoardDaemon`), so the watchdog can end them before it aborts: `abort` runs no `Drop`.
pub(crate) static CHILDREN: Mutex<Vec<libc::pid_t>> = Mutex::new(Vec::new());

/// A test's turn: the lock, and the watchdog that ends the binary when the test overstays `TURN_BUDGET`. Dropping it ends both.
pub(crate) struct Turn {
    _lock: MutexGuard<'static, ()>,
    _done: mpsc::Sender<()>,
}

/// Take the turn and arm the watchdog. Past `TURN_BUDGET` it names the test (libtest names each test's thread after it), kills the
/// daemon children still registered, and aborts, so a wedged run fails loudly instead of holding the machine.
pub(crate) fn daemon_turn() -> Turn {
    let lock = DAEMON_TURN
        .lock()
        .unwrap_or_else(|poisoned| poisoned.into_inner());
    let test = thread::current()
        .name()
        .unwrap_or("<a test on an unnamed thread>")
        .to_string();
    let (done, ended) = mpsc::channel::<()>();
    thread::spawn(move || {
        if ended.recv_timeout(TURN_BUDGET) == Err(mpsc::RecvTimeoutError::Timeout) {
            let children = CHILDREN
                .lock()
                .unwrap_or_else(|poisoned| poisoned.into_inner());
            // Straight to fd 2: libtest captures `eprintln!` from this thread too (it inherits the test's capture) and prints a test's
            // capture only when the test ends, which `abort` prevents (job 34305: the message never appeared).
            let _ = writeln!(
                std::io::stderr(),
                "daemon_e2e: {test} still running after {} s: killing its sp2-daemon children {children:?} and aborting (#1394)",
                TURN_BUDGET.as_secs()
            );
            for &pid in children.iter() {
                // SAFETY: a child this binary spawned and has not reaped (`finish` reaps and unregisters it), so the pid is still ours,
                // as a live process or a zombie: never reused by another process.
                unsafe { libc::kill(pid, libc::SIGKILL) };
            }
            std::process::abort();
        }
    });
    Turn {
        _lock: lock,
        _done: done,
    }
}
