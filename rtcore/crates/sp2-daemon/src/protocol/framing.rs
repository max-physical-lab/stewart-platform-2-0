use std::io::{self, Read, Write};

use super::MAX_IPC_FRAME;

pub fn write_ipc_frame(w: &mut impl Write, kind: u8, payload: &[u8]) -> io::Result<()> {
    let total = 1usize
        .checked_add(payload.len())
        .ok_or_else(|| io::Error::new(io::ErrorKind::InvalidInput, "frame too large"))?;
    if total > MAX_IPC_FRAME {
        return Err(io::Error::new(
            io::ErrorKind::InvalidInput,
            "ipc frame exceeds MAX_IPC_FRAME",
        ));
    }
    w.write_all(&(total as u32).to_le_bytes())?;
    w.write_all(&[kind])?;
    w.write_all(payload)
}

/// Incremental non-blocking IPC frame reader: preserves partial bytes across `WouldBlock`
/// so large or fragmented frames never desynchronize the UDS byte stream.
pub struct FrameReader {
    hdr: [u8; 4],
    hdr_got: usize,
    body: Vec<u8>,
    body_want: usize,
    body_got: usize,
}

impl Default for FrameReader {
    fn default() -> Self {
        Self::new()
    }
}

impl FrameReader {
    pub fn new() -> Self {
        Self {
            hdr: [0u8; 4],
            hdr_got: 0,
            body: Vec::new(),
            body_want: 0,
            body_got: 0,
        }
    }

    /// Try to read the next complete `(kind, payload)` frame without blocking.
    /// Returns `Ok(None)` on `WouldBlock`/`Interrupted`, `Err(UnexpectedEof)` on EOF.
    pub fn try_read(&mut self, r: &mut impl Read) -> io::Result<Option<(u8, Vec<u8>)>> {
        loop {
            if self.body_want == 0 {
                match r.read(&mut self.hdr[self.hdr_got..]) {
                    Ok(0) => {
                        return Err(io::Error::new(
                            io::ErrorKind::UnexpectedEof,
                            "ipc client EOF",
                        ));
                    }
                    Ok(n) => {
                        self.hdr_got += n;
                        if self.hdr_got < 4 {
                            continue;
                        }
                        let total = u32::from_le_bytes(self.hdr) as usize;
                        if total == 0 || total > MAX_IPC_FRAME {
                            return Err(io::Error::new(
                                io::ErrorKind::InvalidData,
                                format!("invalid ipc frame length {total}"),
                            ));
                        }
                        self.body_want = total;
                        self.body_got = 0;
                        self.body.resize(total, 0);
                    }
                    Err(e)
                        if matches!(
                            e.kind(),
                            io::ErrorKind::WouldBlock | io::ErrorKind::Interrupted
                        ) =>
                    {
                        return Ok(None);
                    }
                    Err(e) => return Err(e),
                }
            } else {
                match r.read(&mut self.body[self.body_got..self.body_want]) {
                    Ok(0) => {
                        return Err(io::Error::new(
                            io::ErrorKind::UnexpectedEof,
                            "ipc client EOF mid-frame",
                        ));
                    }
                    Ok(n) => {
                        self.body_got += n;
                        if self.body_got < self.body_want {
                            continue;
                        }
                        let full = std::mem::take(&mut self.body);
                        self.hdr_got = 0;
                        self.body_want = 0;
                        self.body_got = 0;
                        let kind = full[0];
                        return Ok(Some((kind, full[1..].to_vec())));
                    }
                    Err(e)
                        if matches!(
                            e.kind(),
                            io::ErrorKind::WouldBlock | io::ErrorKind::Interrupted
                        ) =>
                    {
                        return Ok(None);
                    }
                    Err(e) => return Err(e),
                }
            }
        }
    }
}

