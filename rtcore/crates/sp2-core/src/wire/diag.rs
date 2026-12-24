//! FDIAG, a follow fault's diagnosis (#1866): its codec (`host/link/wirediag.py` is the Python one).

use crate::LEGS;

use super::decode::{from_us, read_f32, read_i64, read_u16};
use super::encode::{to_f32_opt_nan, to_us};
use super::framing::{WireError, frame};
use super::msg::{DiagRead, FollowDiag, T_FDIAG};

const HEAD: usize = 34;
const READ: usize = 24;
const DATA: usize = 6;

pub(crate) fn encode_diag(msg: &FollowDiag) -> Result<Vec<u8>, WireError> {
    if usize::from(msg.leg) >= LEGS || msg.reads.iter().any(|r| r.data.len() > DATA) {
        return Err(WireError::new("follow diagnosis: leg or data out of range"));
    }
    let mut p = Vec::with_capacity(HEAD + READ * msg.reads.len());
    p.extend_from_slice(&msg.n.to_le_bytes());
    p.extend_from_slice(&[msg.leg, msg.end, msg.hold]);
    p.extend_from_slice(&to_us(msg.t)?.to_le_bytes());
    p.extend_from_slice(&to_us(msg.done)?.to_le_bytes());
    for v in [msg.command, msg.read, msg.origin] {
        p.extend_from_slice(&to_f32_opt_nan(v)?.to_le_bytes());
    }
    let count = u8::try_from(msg.reads.len())
        .map_err(|_| WireError::new("follow diagnosis: too many registers"))?;
    p.push(count);
    for r in &msg.reads {
        p.push(r.code);
        p.extend_from_slice(&to_us(r.asked)?.to_le_bytes());
        p.extend_from_slice(&to_us(r.answered)?.to_le_bytes());
        p.push(r.data.len() as u8);
        let mut data = [0u8; DATA];
        data[..r.data.len()].copy_from_slice(&r.data);
        p.extend_from_slice(&data);
    }
    frame(T_FDIAG, &p)
}

pub(crate) fn decode_diag(p: &[u8]) -> Result<FollowDiag, WireError> {
    if p.len() < HEAD || p.len() != HEAD + READ * usize::from(p[HEAD - 1]) {
        return Err(WireError::new(format!(
            "follow diagnosis: {} bytes",
            p.len()
        )));
    }
    let mut at = 0;
    let n = read_u16(p, &mut at)?;
    let (leg, end, hold) = (p[at], p[at + 1], p[at + 2]);
    at += 3;
    if usize::from(leg) >= LEGS {
        return Err(WireError::new(format!("follow diagnosis: leg {leg}")));
    }
    let t = from_us(read_i64(p, &mut at)?);
    let done = from_us(read_i64(p, &mut at)?);
    let command = f64::from(read_f32(p, &mut at)?);
    let read = f64::from(read_f32(p, &mut at)?);
    let origin = f64::from(read_f32(p, &mut at)?);
    let mut reads = Vec::with_capacity(usize::from(p[at]));
    for r in p[HEAD..].as_chunks::<READ>().0 {
        let mut at = 1;
        let asked = from_us(read_i64(r, &mut at)?);
        let answered = from_us(read_i64(r, &mut at)?);
        let len = usize::from(r[at]);
        let data = r[at + 1..].get(..len).ok_or_else(|| {
            WireError::new(format!("follow diagnosis: {len} bytes of a register"))
        })?;
        reads.push(DiagRead {
            code: r[0],
            asked,
            answered,
            data: data.to_vec(),
        });
    }
    Ok(FollowDiag {
        n,
        leg,
        end,
        hold,
        t,
        done,
        command,
        read,
        origin,
        reads,
    })
}
