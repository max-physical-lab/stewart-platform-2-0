//! The daemon's one way to say something on stderr (#1393). A failed write is dropped: `eprintln!` panics on one, and stderr fails
//! exactly when it matters most. The hub reads it through a pipe (host/rtclient/conn.py), so when the hub dies the next write gets EPIPE
//! (Rust ignores SIGPIPE), and a panic there takes down the thread that was ending the daemon (the sig-watch thread, the IPC thread on
//! the client's EOF), so the daemon kept the port. #1356 found the same in the raw log's threads.

use std::io::{self, Write};

/// A line on stderr, or nothing when stderr cannot take it.
pub fn warn(msg: &str) {
    warn_to(&mut io::stderr().lock(), msg);
}

fn warn_to(out: &mut impl Write, msg: &str) {
    let _ = writeln!(out, "{msg}");
}

#[cfg(all(test, machine = "stewart"))]
mod tests {
    use super::*;

    #[test]
    fn warn_survives_a_failed_write() {
        struct Closed;
        impl Write for Closed {
            fn write(&mut self, _: &[u8]) -> io::Result<usize> {
                Err(io::Error::from(io::ErrorKind::BrokenPipe))
            }
            fn flush(&mut self) -> io::Result<()> {
                Ok(())
            }
        }
        warn_to(&mut Closed, "a diagnostic that cannot be written");
    }
}
