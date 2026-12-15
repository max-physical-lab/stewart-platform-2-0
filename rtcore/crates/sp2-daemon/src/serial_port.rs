//! Low-level POSIX non-blocking serial/pty port wrapper with `flock` + `TIOCEXCL`
//! exclusive locking, verified raw termios, and bounded writes.

use std::ffi::CString;
use std::io;
use std::os::fd::RawFd;
use std::time::{Duration, Instant};

pub struct PortFd {
    fd: RawFd,
}

impl PortFd {
    pub fn open(path: &str) -> io::Result<Self> {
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
        let port = Self { fd };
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
        Ok(n as usize)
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
        // SAFETY: fd was opened by this struct.
        unsafe {
            libc::close(self.fd);
        }
    }
}
