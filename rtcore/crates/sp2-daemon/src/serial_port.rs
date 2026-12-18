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
        Ok(port)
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
            // What the port holds from before this open is the board's past, not its state now: a handshake that read it would judge a
            // board that is driving by a STATUS from when it was off, and send it no startup stop (#1484). What the flush cannot reach
            // is `serial_handshake.rs` `connect_probe`'s.
            if libc::tcflush(self.fd, libc::TCIFLUSH) != 0 {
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
