//! Framing primitives for the PC <-> G474 USB wire:
//! CRC-16/CCITT-FALSE, IEEE CRC-32 (for CONFIG), and canonical COBS.

use std::fmt;

/// Maximum unencoded frame bytes (type + payload + crc16) before COBS.
pub const MAX_FRAME: usize = crate::fw_cfg::MAX_FRAME;

/// Error produced when encoding or decoding a wire frame fails.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct WireError(pub String);

impl WireError {
    pub fn new(msg: impl Into<String>) -> Self {
        Self(msg.into())
    }
}

impl fmt::Display for WireError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(&self.0)
    }
}

impl std::error::Error for WireError {}

/// CRC-16/CCITT-FALSE (poly 0x1021, init 0xFFFF, no reflection, no final xor).
/// Check value for `b"123456789"` is `0x29B1`.
pub fn crc16(data: &[u8]) -> u16 {
    let mut crc: u16 = 0xFFFF;
    for &b in data {
        crc ^= u16::from(b) << 8;
        for _ in 0..8 {
            if (crc & 0x8000) != 0 {
                crc = (crc << 1) ^ 0x1021;
            } else {
                crc <<= 1;
            }
        }
    }
    crc
}

/// Standard IEEE 802.3 CRC-32 (matches Python `zlib.crc32` and G474 `fw_crc32`).
pub fn crc32(data: &[u8]) -> u32 {
    let mut crc: u32 = 0xFFFF_FFFF;
    for &b in data {
        crc ^= u32::from(b);
        for _ in 0..8 {
            let mask = (crc & 1).wrapping_neg();
            crc = (crc >> 1) ^ (0xEDB8_8320 & mask);
        }
    }
    !crc
}

/// Canonical COBS encode: a full run of 254 non-zero bytes emits `0xFF` + run
/// with no trailing `0x01` when input ends on that boundary.
pub fn cobs_encode(data: &[u8]) -> Vec<u8> {
    let mut out = Vec::with_capacity(data.len() + data.len() / 254 + 2);
    cobs_encode_into(data, &mut out);
    out
}

/// Canonical COBS encode into a caller-owned buffer (cleared first).
fn cobs_encode_into(data: &[u8], out: &mut Vec<u8>) {
    out.clear();
    if data.is_empty() {
        out.push(1);
        return;
    }
    let mut i = 0;
    while i < data.len() {
        let code_idx = out.len();
        out.push(0);
        let mut count: u8 = 1;
        while i < data.len() && data[i] != 0 && count < 0xFF {
            out.push(data[i]);
            i += 1;
            count += 1;
        }
        out[code_idx] = count;
        if count < 0xFF && i < data.len() && data[i] == 0 {
            i += 1;
            if i == data.len() {
                out.push(1);
            }
        }
    }
}

/// Decode one COBS body (bytes before the `0x00` delimiter).
pub fn cobs_decode(data: &[u8]) -> Result<Vec<u8>, WireError> {
    let mut out = Vec::with_capacity(data.len());
    cobs_decode_into(data, &mut out)?;
    Ok(out)
}

/// Decode one COBS body into a caller-owned buffer (cleared first).
fn cobs_decode_into(data: &[u8], out: &mut Vec<u8>) -> Result<(), WireError> {
    out.clear();
    let n = data.len();
    let mut i = 0;
    while i < n {
        let code = usize::from(data[i]);
        if code == 0 || i + code > n {
            return Err(WireError::new("bad COBS block"));
        }
        out.extend_from_slice(&data[i + 1..i + code]);
        i += code;
        if code != 0xFF && i < n {
            out.push(0);
        }
    }
    Ok(())
}

/// Wrap `(kind, payload)` as `COBS(kind, payload, crc16_le) + 0x00`.
pub fn frame(kind: u8, payload: &[u8]) -> Result<Vec<u8>, WireError> {
    if payload.len() + 3 > MAX_FRAME {
        return Err(WireError::new(format!(
            "frame body {} bytes exceeds MAX_FRAME ({MAX_FRAME})",
            payload.len() + 3
        )));
    }
    let mut body = Vec::with_capacity(payload.len() + 3);
    body.push(kind);
    body.extend_from_slice(payload);
    let c = crc16(&body);
    body.extend_from_slice(&c.to_le_bytes());
    let mut out = Vec::with_capacity(body.len() + body.len() / 254 + 3);
    cobs_encode_into(&body, &mut out);
    out.push(0);
    Ok(out)
}

#[cfg(all(test, machine = "stewart"))]
mod tests {
    use super::*;

    #[test]
    fn crc16_standard_check_value() {
        assert_eq!(crc16(b"123456789"), 0x29B1);
        assert_eq!(crc16(b""), 0xFFFF);
    }

    /// The IEEE check value (the same `0xCBF43926` zlib.crc32 and the G474's `fw_crc32` give).
    #[test]
    fn crc32_standard_check_value() {
        assert_eq!(crc32(b"123456789"), 0xCBF4_3926);
        assert_eq!(crc32(b""), 0);
    }

    #[test]
    fn cobs_roundtrip_edge_cases() {
        let cases: &[&[u8]] = &[b"", b"\x00", b"\x00\x00", b"\x11\x22\x00\x33"];
        for &c in cases {
            let enc = cobs_encode(c);
            assert!(!enc.contains(&0));
            let dec = cobs_decode(&enc);
            assert_eq!(dec.as_deref(), Ok(c));
        }
    }
}
