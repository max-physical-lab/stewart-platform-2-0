//! Low-level POSIX non-blocking serial/pty port wrapper with `flock` + `TIOCEXCL`
//! exclusive locking, verified raw termios, and bounded writes.

use std::cell::RefCell;
use std::ffi::CString;
use std::io::{self, Write};
use std::os::fd::RawFd;
use std::rc::Rc;
use std::time::{Duration, Instant};

use crate::rawlog::RawTap;

pub struct PortFd {
    fd: RawFd,
    /// The raw link log's tap: every byte read from or written to this port is recorded through it. Shared by the ports of
    /// one serial thread, so a reconnect keeps the same log. None: no raw log.
    tap: Option<Rc<RefCell<RawTap>>>,
}

impl PortFd {
    pub fn open(path: &str, tap: Option<Rc<RefCell<RawTap>>>) -> io::Result<Self> {
        let c_path = CString::new(path)
            .map_err(|_| io::Error::new(io::ErrorKind::InvalidInput, "NUL in serial path"))?;
        // SAFETY: POSIX open on a valid NUL-terminated path with O_CLOEXEC.
        let fd = unsafe {
            libc::open(
                c_path.as_ptr(),
                libc::O_RDWR | libc::O_NOCTTY | libc::O_NONBLOCK | libc::O_CLOEXEC,
            )
        };
        if fd < 0 {
            return Err(io::Error::last_os_error());
        }
        let port = Self { fd, tap };
        port.configure_raw()?;
        port.drain_held()?;
        Ok(port)
    }

    /// Reads what the port already holds at the open, records it in the raw log as the up bytes it is, and hands none of it on.
    ///
    /// Those bytes are the board's past, not its state now: a handshake that decoded them would judge a board that is driving by a STATUS
    /// from when it was off, and send it no startup stop (#1484). They are still bytes that crossed the link, so they go to the raw log,
    /// stamped with the link time of the open, and a line on stderr says how many there were (#1487). A flush would drop them unrecorded:
    /// a Linux pty holds what the board wrote before the open, which the raw log then missed. Only the count held at the open is read; what
    /// arrives after it, and what the layers below the tty still deliver, is `serial_handshake.rs` `connect_probe`'s.
    fn drain_held(&self) -> io::Result<()> {
        let mut held: libc::c_int = 0;
        // SAFETY: FIONREAD writes one c_int through a valid pointer.
        #[allow(clippy::useless_conversion)]
        if unsafe { libc::ioctl(self.fd, libc::FIONREAD as _, &mut held) } != 0 {
            return Err(io::Error::last_os_error());
        }
        let mut left = usize::try_from(held).unwrap_or(0);
        let total = left;
        let mut buf = [0u8; 4096];
        while left > 0 {
            let want = left.min(buf.len());
            match self.read_nonblock(&mut buf[..want])? {
                0 => break, // (the count was a bound, not a promise: nothing more to read now)
                n => left -= n,
            }
        }
        let drained = total - left;
        if drained > 0 {
            // (a write, not `eprintln!`: the serial thread must not panic when stderr is gone)
            let _ = writeln!(
                io::stderr().lock(),
                "sp2-daemon serial: {drained} bytes held from before the open: in the raw log, not decoded"
            );
        }
        Ok(())
    }

    fn configure_raw(&self) -> io::Result<()> {
        // SAFETY: self.fd is an open file descriptor owned by self (Drop closes it on Err).
        unsafe {
            // `flock` matches `pyserial(exclusive=True)` so Python and sp2-daemon never race on a port.
            if libc::flock(self.fd, libc::LOCK_EX | libc::LOCK_NB) != 0 {
                return Err(io::Error::last_os_error());
            }
            #[allow(clippy::useless_conversion)]
            if libc::ioctl(self.fd, libc::TIOCEXCL as _) != 0 {
                let err = io::Error::last_os_error();
                if err.raw_os_error() != Some(libc::ENOTTY)
                    && err.raw_os_error() != Some(libc::ENOTSUP)
                {
                    return Err(err);
                }
            }
            let mut tio: libc::termios = std::mem::zeroed();
            if libc::tcgetattr(self.fd, &mut tio) != 0 {
                return Err(io::Error::last_os_error());
            }
            libc::cfmakeraw(&mut tio);
            tio.c_cflag |= libc::CLOCAL | libc::CREAD;
            if libc::cfsetspeed(&mut tio, libc::B115200) != 0 {
                return Err(io::Error::last_os_error());
            }
            if libc::tcsetattr(self.fd, libc::TCSANOW, &tio) != 0 {
                return Err(io::Error::last_os_error());
            }
        }
        Ok(())
    }

    pub fn poll_read(&self, timeout_ms: i32) -> io::Result<bool> {
        let mut pfd = libc::pollfd {
            fd: self.fd,
            events: libc::POLLIN,
            revents: 0,
        };
        // SAFETY: valid pollfd pointer for 1 fd.
        let rc = unsafe { libc::poll(&mut pfd, 1, timeout_ms.max(0)) };
        if rc < 0 {
            let err = io::Error::last_os_error();
            if err.kind() == io::ErrorKind::Interrupted {
                return Ok(false);
            }
            return Err(err);
        }
        if (pfd.revents & (libc::POLLHUP | libc::POLLERR | libc::POLLNVAL)) != 0
            && (pfd.revents & libc::POLLIN) == 0
        {
            return Err(io::Error::new(io::ErrorKind::BrokenPipe, "serial hangup"));
        }
        Ok((pfd.revents & libc::POLLIN) != 0)
    }

    pub fn read_nonblock(&self, buf: &mut [u8]) -> io::Result<usize> {
        // SAFETY: valid buffer pointer and length.
        let n = unsafe { libc::read(self.fd, buf.as_mut_ptr().cast(), buf.len()) };
        if n < 0 {
            let err = io::Error::last_os_error();
            if err.kind() == io::ErrorKind::WouldBlock || err.kind() == io::ErrorKind::Interrupted {
                return Ok(0);
            }
            return Err(err);
        }
        if n == 0 {
            return Err(io::Error::new(io::ErrorKind::UnexpectedEof, "serial EOF"));
        }
        let got = n as usize;
        if let Some(tap) = &self.tap {
            tap.borrow_mut().up(&buf[..got]);
        }
        Ok(got)
    }

    /// Write a frame prefixed by a `0x00` COBS resync delimiter so a partial prior
    /// write cannot corrupt an emergency `POWER(stop)` frame's CRC.
    pub fn write_resync_frame(&self, frame: &[u8], timeout_ms: u64) -> io::Result<()> {
        let mut buf = Vec::with_capacity(1 + frame.len());
        buf.push(0x00);
        buf.extend_from_slice(frame);
        self.write_all_bounded(&buf, timeout_ms)
    }

    pub fn write_all_bounded(&self, data: &[u8], timeout_ms: u64) -> io::Result<()> {
        // Recorded before the write: what was tried is data, also where the write then fails (`linkcore.py` logs those too).
        if let Some(tap) = &self.tap {
            tap.borrow_mut().down(data);
        }
        let mut written = 0;
        let deadline = Instant::now() + Duration::from_millis(timeout_ms);
        while written < data.len() {
            // SAFETY: valid slice offset.
            let n = unsafe {
                libc::write(
                    self.fd,
                    data[written..].as_ptr().cast(),
                    data.len() - written,
                )
            };
            if n > 0 {
                written += n as usize;
                continue;
            }
            if n == 0 {
                return Err(io::Error::new(io::ErrorKind::WriteZero, "serial write 0"));
            }
            let err = io::Error::last_os_error();
            if err.kind() != io::ErrorKind::WouldBlock && err.kind() != io::ErrorKind::Interrupted {
                return Err(err);
            }
            let now = Instant::now();
            if now >= deadline {
                return Err(io::Error::new(
                    io::ErrorKind::TimedOut,
                    "serial write timeout",
                ));
            }
            let rem = ((deadline - now).as_millis() as i32).clamp(1, 20);
            let mut pfd = libc::pollfd {
                fd: self.fd,
                events: libc::POLLOUT,
                revents: 0,
            };
            // SAFETY: valid pollfd pointer.
            let _ = unsafe { libc::poll(&mut pfd, 1, rem) };
        }
        Ok(())
    }
}

impl Drop for PortFd {
    fn drop(&mut self) {
        // The exclusive mode `configure_raw` set goes with this connection. A Linux pty keeps its tty while the master is open, and with it
        // the flag: left set, this daemon's own reopen fails with EBUSY and the link never comes back (#1469). A real tty drops it at the
        // last close, so there the clear changes nothing. A failure is reported, not raised: the close must happen either way.
        // SAFETY: fd was opened by this struct; TIOCNXCL takes no argument.
        #[allow(clippy::useless_conversion)]
        let cleared = unsafe { libc::ioctl(self.fd, libc::TIOCNXCL as _) };
        if cleared != 0 {
            let err = io::Error::last_os_error();
            if err.raw_os_error() != Some(libc::ENOTTY) && err.raw_os_error() != Some(libc::ENOTSUP)
            {
                // (a write, not `eprintln!`: a drop must not panic when stderr is gone)
                let _ = writeln!(
                    io::stderr().lock(),
                    "sp2-daemon serial: TIOCNXCL at close: {err}"
                );
            }
        }
        // SAFETY: fd was opened by this struct.
        unsafe {
            libc::close(self.fd);
        }
    }
}

/// Test support: a pty pair a test plays a board on. `master` is the board's end, `slave` the port's end, kept open so the tty holds what the
/// board writes before the port is opened, and `path` the name `PortFd::open` takes. Raw from the start, as a board's port is: a cooked pty
/// echoes what the board writes back to it, mangled (ECHOCTL).
#[cfg(all(test, machine = "stewart"))]
pub(crate) struct TestPty {
    pub master: RawFd,
    pub slave: RawFd,
    pub path: String,
}

#[cfg(all(test, machine = "stewart"))]
impl TestPty {
    #[allow(clippy::expect_used)]
    pub(crate) fn open() -> Self {
        let (mut master, mut slave) = (0, 0);
        // openpty writes the slave's path here: ttyname's static buffer is shared by every test thread and crashed the lib
        // tests (SIGSEGV in about half the oscar runs, 12-22).
        let mut name = [0 as libc::c_char; 256];
        // SAFETY: openpty fills two fds and the name buffer (macOS writes at most 128 bytes); termios and winsize may be null.
        let rc = unsafe {
            libc::openpty(
                &mut master,
                &mut slave,
                name.as_mut_ptr(),
                std::ptr::null_mut(),
                std::ptr::null_mut(),
            )
        };
        assert_eq!(rc, 0, "openpty");
        // SAFETY: tcgetattr/cfmakeraw/tcsetattr on the open slave fd with a zeroed termios they fill.
        unsafe {
            let mut tio: libc::termios = std::mem::zeroed();
            assert_eq!(libc::tcgetattr(slave, &mut tio), 0, "tcgetattr");
            libc::cfmakeraw(&mut tio);
            assert_eq!(libc::tcsetattr(slave, libc::TCSANOW, &tio), 0, "tcsetattr");
        }
        // SAFETY: openpty returned 0, so it wrote a NUL-terminated path into `name`.
        let path = unsafe { std::ffi::CStr::from_ptr(name.as_ptr()) }
            .to_string_lossy()
            .into_owned();
        Self {
            master,
            slave,
            path,
        }
    }

    /// The board goes away: its end is closed (once), and the port's writes fail.
    pub(crate) fn close_master(&mut self) {
        if self.master >= 0 {
            // SAFETY: close the master fd openpty returned, once.
            unsafe { libc::close(self.master) };
            self.master = -1;
        }
    }

    /// Closes the fds openpty returned that are still open.
    pub(crate) fn close(mut self) {
        self.close_master();
        // SAFETY: close the slave fd openpty returned, once.
        unsafe { libc::close(self.slave) };
    }
}

/// Test support: what the tty behind `fd` holds in its input queue, waiting (up to 2 s) until it holds `want`. A Linux pty hands a master's
/// write to the line discipline from a worker, so bytes written just before an open may not be held yet: a test that means "the port holds
/// these at the open" waits for it here (#1487; without the wait the #1484 handshake test failed 3 of 40 runs on Linux, job 33442).
#[cfg(all(test, machine = "stewart"))]
pub(crate) fn held_after(fd: RawFd, want: usize) -> usize {
    let deadline = Instant::now() + Duration::from_secs(2);
    loop {
        let mut held: libc::c_int = 0;
        // SAFETY: FIONREAD writes one c_int through a valid pointer.
        #[allow(clippy::useless_conversion)]
        let rc = unsafe { libc::ioctl(fd, libc::FIONREAD as _, &mut held) };
        let held = if rc == 0 {
            usize::try_from(held).unwrap_or(0)
        } else {
            0
        };
        if held >= want || Instant::now() >= deadline {
            return held;
        }
        std::thread::sleep(Duration::from_millis(1));
    }
}

#[cfg(all(test, machine = "stewart"))]
#[allow(clippy::unwrap_used, clippy::expect_used)]
mod tests {
    use super::*;
    use crate::rawlog::{HEADER_LEN, UP};

    /// #1487: what the port holds at the open crossed the link, so it is in the raw log, as up bytes, whole; and the reader gets none of it
    /// (#1484: it is the board's past). The pty's slave stays open, so the bytes are held on macOS as on Linux.
    #[test]
    fn the_bytes_held_at_the_open_go_to_the_raw_log_and_never_to_the_reader() {
        let pty = TestPty::open();
        let (master, slave, path) = (pty.master, pty.slave, pty.path.clone());
        let past: Vec<u8> = (0..600u32).map(|i| (i % 251) as u8).collect(); // (under any pty's input queue: the write must not block)
        // SAFETY: write to the open master fd from a valid buffer.
        let n = unsafe { libc::write(master, past.as_ptr().cast(), past.len()) };
        assert_eq!(n, past.len() as isize, "write to the pty");
        assert_eq!(
            held_after(slave, past.len()),
            past.len(),
            "the pty holds what was written"
        );
        let (tap, mut ring) = RawTap::into_ring(7.5);
        let port = PortFd::open(&path, Some(Rc::new(RefCell::new(tap)))).expect("open the pty");
        let mut rest = [0u8; 64];
        let after = port.read_nonblock(&mut rest).expect("read after the open");
        drop(port);
        pty.close();
        assert_eq!(
            after, 0,
            "the reader got {after} bytes from before the open"
        );
        let mut bytes = Vec::new();
        while let Ok(b) = ring.pop() {
            bytes.push(b);
        }
        let mut up = Vec::new();
        let mut at = 0;
        while at < bytes.len() {
            let t = f64::from_le_bytes(bytes[at..at + 8].try_into().unwrap());
            let dir = bytes[at + 8];
            let len =
                u32::from_le_bytes(bytes[at + 9..at + HEADER_LEN].try_into().unwrap()) as usize;
            assert_eq!((t, dir), (7.5, UP), "a record of the drain");
            up.extend_from_slice(&bytes[at + HEADER_LEN..at + HEADER_LEN + len]);
            at += HEADER_LEN + len;
        }
        assert_eq!(
            up,
            past,
            "the raw log holds {} of the {} bytes held at the open",
            up.len(),
            past.len()
        );
    }
}
