//! Low-level POSIX non-blocking serial/pty port wrapper with `TIOCEXCL` and bounded writes.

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
        // SAFETY: POSIX open/termios on a valid NUL-terminated path.
        let fd = unsafe {
            libc::open(
                c_path.as_ptr(),
                libc::O_RDWR | libc::O_NOCTTY | libc::O_NONBLOCK,
            )
        };
        if fd < 0 {
            return Err(io::Error::last_os_error());
        }
        // SAFETY: configure raw non-canonical serial/pty parameters and exclusive lock.
        unsafe {
            let _ = libc::ioctl(fd, libc::TIOCEXCL as libc::c_ulong);
            let mut tio: libc::termios = std::mem::zeroed();
            if libc::tcgetattr(fd, &mut tio) == 0 {
                libc::cfmakeraw(&mut tio);
                tio.c_cflag |= libc::CLOCAL | libc::CREAD;
                let _ = libc::cfsetspeed(&mut tio, libc::B115200);
                let _ = libc::tcsetattr(fd, libc::TCSANOW, &tio);
            }
        }
        Ok(Self { fd })
    }

    pub fn poll_read(&self, timeout_ms: i32) -> io::Result<bool> {
        let mut pfd = libc::pollfd {
            fd: self.fd,
            events: libc::POLLIN,
            revents: 0,
        };
        // SAFETY: valid pollfd pointer for 1 fd.
        let rc = unsafe { libc::poll(&mut pfd, 1, timeout_ms) };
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

    pub fn write_all_bounded(&self, data: &[u8], timeout_ms: i32) -> io::Result<()> {
        let mut written = 0;
        let deadline = Instant::now() + Duration::from_millis(timeout_ms as u64);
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
            let rem = (deadline - now).as_millis().min(20) as i32;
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
