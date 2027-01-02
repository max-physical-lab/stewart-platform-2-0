//! Decoder for all PC <-> G474 wire frames (`hwc/motor/wire.py`).

use crate::AXES;

use super::diag::decode_diag;
use super::framing::{MAX_FRAME, WireError, cobs_decode, crc16};
use super::health::{decode_fan_tail, decode_health_body, decode_mpwr_tail};
use super::msg::*;

pub(crate) fn from_us(us: i64) -> f64 {
    if us == NONE_US {
        f64::NAN
    } else {
        (us as f64) * 1e-6
    }
}

fn read_text(b: &[u8], at: usize) -> Result<(String, usize), WireError> {
    if at >= b.len() {
        return Err(WireError::new("text runs past the frame"));
    }
    let n = usize::from(b[at]);
    let end = at + 1 + n;
    if end > b.len() {
        return Err(WireError::new("text runs past the frame"));
    }
    let s = String::from_utf8_lossy(&b[at + 1..end]).into_owned();
    Ok((s, end))
}

pub(crate) fn read_u16(b: &[u8], at: &mut usize) -> Result<u16, WireError> {
    if *at + 2 > b.len() {
        return Err(WireError::new("truncated u16"));
    }
    let v = u16::from_le_bytes([b[*at], b[*at + 1]]);
    *at += 2;
    Ok(v)
}

fn read_i16(b: &[u8], at: &mut usize) -> Result<i16, WireError> {
    if *at + 2 > b.len() {
        return Err(WireError::new("truncated i16"));
    }
    let v = i16::from_le_bytes([b[*at], b[*at + 1]]);
    *at += 2;
    Ok(v)
}

fn read_u32(b: &[u8], at: &mut usize) -> Result<u32, WireError> {
    if *at + 4 > b.len() {
        return Err(WireError::new("truncated u32"));
    }
    let v = u32::from_le_bytes([b[*at], b[*at + 1], b[*at + 2], b[*at + 3]]);
    *at += 4;
    Ok(v)
}

pub(crate) fn read_i64(b: &[u8], at: &mut usize) -> Result<i64, WireError> {
    if *at + 8 > b.len() {
        return Err(WireError::new("truncated i64"));
    }
    let v = i64::from_le_bytes([
        b[*at],
        b[*at + 1],
        b[*at + 2],
        b[*at + 3],
        b[*at + 4],
        b[*at + 5],
        b[*at + 6],
        b[*at + 7],
    ]);
    *at += 8;
    Ok(v)
}

pub(crate) fn read_f32(b: &[u8], at: &mut usize) -> Result<f32, WireError> {
    if *at + 4 > b.len() {
        return Err(WireError::new("truncated f32"));
    }
    let v = f32::from_le_bytes([b[*at], b[*at + 1], b[*at + 2], b[*at + 3]]);
    *at += 4;
    Ok(v)
}

/// Decode one COBS body (bytes before its trailing `0x00`).
pub fn decode(raw: &[u8]) -> Result<WireMsg, WireError> {
    let body = cobs_decode(raw)?;
    if body.len() < 3 || body.len() > MAX_FRAME {
        return Err(WireError::new(format!("frame of {} bytes", body.len())));
    }
    let split = body.len() - 2;
    let want_crc = u16::from_le_bytes([body[split], body[split + 1]]);
    if want_crc != crc16(&body[..split]) {
        return Err(WireError::new("bad CRC"));
    }
    let kind = body[0];
    let p = &body[1..split];
    match kind {
        T_TARGET => decode_target(p).map(WireMsg::Target),
        T_POWER => decode_power(p).map(WireMsg::Power),
        T_CONFIG => decode_config(p).map(WireMsg::Config),
        T_ORIGIN => decode_origin(p).map(WireMsg::Origin),
        T_STATUS => decode_status(p).map(WireMsg::Status),
        T_HEALTH => decode_health_body(p).map(|h| WireMsg::Health(Box::new(h))),
        T_REPLY => decode_reply(p).map(WireMsg::Reply),
        T_AUX => decode_aux(p).map(|(seq, text)| WireMsg::Aux(AuxCmd { seq, text })),
        T_AUXLINE => decode_aux(p).map(|(seq, text)| WireMsg::AuxLine(AuxLine { seq, text })),
        T_FAN => decode_fan_cmd(p).map(WireMsg::Fan),
        T_FANST => decode_fan_state(p).map(WireMsg::FanState),
        T_LIGHT => {
            decode_light(p, true).map(|(seq, level)| WireMsg::Light(LightCmd { seq, level }))
        }
        T_LIGHTST => decode_light(p, false)
            .map(|(seq, level)| WireMsg::LightState(LightState { seq, level })),
        T_MOTION => decode_motion(p).map(WireMsg::Motion),
        T_MPWR => decode_mpwr_cmd(p).map(WireMsg::Mpwr),
        T_MPWRST => decode_mpwr_state(p).map(WireMsg::MpwrState),
        T_FDIAG => decode_diag(p).map(|d| WireMsg::FollowDiag(Box::new(d))),
        _ => Err(WireError::new(format!("unknown frame type 0x{kind:02x}"))),
    }
}

fn decode_target(p: &[u8]) -> Result<Target, WireError> {
    if p.len() != 8 + 4 * AXES {
        return Err(WireError::new("target: wrong length"));
    }
    let mut at = 0;
    let tag_s = from_us(read_i64(p, &mut at)?);
    let mut q = [0.0f64; AXES];
    for slot in &mut q {
        *slot = f64::from(read_f32(p, &mut at)?);
    }
    Ok(Target { tag_s, q })
}

fn decode_power(p: &[u8]) -> Result<PowerCmd, WireError> {
    if p.len() < 3 {
        return Err(WireError::new("power: truncated"));
    }
    let mut at = 0;
    let seq = read_u16(p, &mut at)?;
    let action = PowerAction::from_code(p[at])?;
    at += 1;
    if action == PowerAction::Reboot {
        if p.len() != 4 || usize::from(p[at]) >= AXES {
            return Err(WireError::new("power reboot: invalid leg"));
        }
        Ok(PowerCmd {
            seq,
            action,
            leg: Some(p[at]),
        })
    } else {
        if p.len() != 3 {
            return Err(WireError::new("power: trailing bytes"));
        }
        Ok(PowerCmd {
            seq,
            action,
            leg: None,
        })
    }
}

fn decode_config(p: &[u8]) -> Result<ConfigCmd, WireError> {
    const BASE: usize = 2 + 6 * AXES;
    const WITH_REF: usize = BASE + 1 + 4 * AXES;
    if p.len() != BASE && p.len() != WITH_REF {
        return Err(WireError::new(format!(
            "config: {} bytes of payload",
            p.len()
        )));
    }
    let mut at = 0;
    let seq = read_u16(p, &mut at)?;
    let mut addr = [0u8; AXES];
    addr.copy_from_slice(&p[at..at + AXES]);
    at += AXES;
    let mut sign = [0i8; AXES];
    for slot in &mut sign {
        *slot = p[at] as i8;
        at += 1;
    }
    let mut turns = [0i16; AXES];
    for slot in &mut turns {
        *slot = read_i16(p, &mut at)?;
    }
    let mut current = [0u16; AXES];
    for slot in &mut current {
        *slot = read_u16(p, &mut at)?;
    }
    let q_ref = if p.len() == WITH_REF {
        let mask = p[at];
        at += 1;
        if mask & !QOK_ALL != 0 {
            return Err(WireError::new(format!("config q_ref mask 0x{mask:02x}")));
        }
        let mut refs = [None; AXES];
        for (i, slot) in refs.iter_mut().enumerate() {
            let v = read_f32(p, &mut at)?;
            if (mask >> i) & 1 != 0 {
                *slot = Some(v);
            }
        }
        if refs.iter().any(Option::is_some) {
            Some(refs)
        } else {
            None
        }
    } else {
        None
    };
    Ok(ConfigCmd {
        seq,
        addr,
        sign,
        turns,
        current,
        q_ref,
    })
}

fn decode_origin(p: &[u8]) -> Result<OriginCmd, WireError> {
    if p.len() != 2 + 2 * AXES {
        return Err(WireError::new("origin: wrong length"));
    }
    let mut at = 0;
    let seq = read_u16(p, &mut at)?;
    let mut turns = [0i16; AXES];
    for slot in &mut turns {
        *slot = read_i16(p, &mut at)?;
    }
    Ok(OriginCmd { seq, turns })
}

fn decode_status(p: &[u8]) -> Result<StatusMsg, WireError> {
    const FIXED: usize = 28 + 13 * AXES + 5;
    if p.len() < FIXED + 1 {
        return Err(WireError::new("status: truncated"));
    }
    let mut at = 0;
    let seq = read_u16(p, &mut at)?;
    let state = BoardState::from_code(p[at])?;
    let flags = p[at + 1];
    at += 2;
    let fw = read_u32(p, &mut at)?;
    let cfg = read_u32(p, &mut at)?;
    let now = from_us(read_i64(p, &mut at)?);
    let off = from_us(read_i64(p, &mut at)?);
    let mut t = [0.0f64; AXES];
    for slot in &mut t {
        *slot = from_us(read_i64(p, &mut at)?);
    }
    let mut q = [0.0f64; AXES];
    for slot in &mut q {
        *slot = f64::from(read_f32(p, &mut at)?);
    }
    let mut drives = [DriveState::Off; AXES];
    for slot in &mut drives {
        *slot = DriveState::from_code(p[at])?;
        at += 1;
    }
    let tgt = read_u16(p, &mut at)?;
    let ack = read_u16(p, &mut at)?;
    let qok = p[at];
    at += 1;
    let (text, end) = read_text(p, at)?;
    if end != p.len() {
        return Err(WireError::new("status: trailing bytes"));
    }
    let back_mask = if flags & ST_PINGS != 0 {
        Some((flags >> ST_BACK_SHIFT) & QOK_ALL)
    } else {
        None
    };
    Ok(StatusMsg {
        seq,
        status: Status {
            t,
            q,
            state,
            drives,
            fault: if text.is_empty() { None } else { Some(text) },
            clearable: (flags & ST_CLEARABLE) != 0,
            now,
            off,
            back_mask,
        },
        fw,
        cfg,
        tgt,
        ack,
        qok,
    })
}

fn decode_aux(p: &[u8]) -> Result<(u16, String), WireError> {
    if p.len() < 3 {
        return Err(WireError::new("aux: truncated"));
    }
    let mut at = 0;
    let seq = read_u16(p, &mut at)?;
    let n = usize::from(p[at]);
    at += 1;
    if n != p.len() - at {
        return Err(WireError::new("aux: length mismatch"));
    }
    let text = std::str::from_utf8(&p[at..])
        .map_err(|_| WireError::new("aux: non-ASCII body"))?
        .to_string();
    if !aux_body_ok(&text) {
        return Err(WireError::new("aux: invalid characters"));
    }
    Ok((seq, text))
}

fn decode_reply(p: &[u8]) -> Result<Reply, WireError> {
    if p.len() < 4 {
        return Err(WireError::new("reply: truncated"));
    }
    let mut at = 0;
    let seq = read_u16(p, &mut at)?;
    let ok = p[at] != 0;
    at += 1;
    let (text, end) = read_text(p, at)?;
    if end != p.len() {
        return Err(WireError::new("reply: trailing bytes"));
    }
    Ok(Reply { seq, ok, text })
}

fn decode_fan_cmd(p: &[u8]) -> Result<FanCmd, WireError> {
    if p.len() != 4 {
        return Err(WireError::new("fan: wrong length"));
    }
    let mut at = 0;
    let seq = read_u16(p, &mut at)?;
    let level = read_u16(p, &mut at)?;
    if level > FAN_LEVEL_MAX && level != FAN_QUERY {
        return Err(WireError::new(format!("fan level {level}")));
    }
    Ok(FanCmd { seq, level })
}

fn decode_fan_state(p: &[u8]) -> Result<FanState, WireError> {
    if p.len() != 9 {
        return Err(WireError::new("fanst: wrong length"));
    }
    let mut at = 0;
    let seq = read_u16(p, &mut at)?;
    decode_fan_tail(&p[at..], seq)
}

fn decode_light(p: &[u8], allow_query: bool) -> Result<(u16, u16), WireError> {
    if p.len() != 4 {
        return Err(WireError::new("light: wrong length"));
    }
    let mut at = 0;
    let seq = read_u16(p, &mut at)?;
    let level = read_u16(p, &mut at)?;
    if level > LIGHT_LEVEL_MAX && !(allow_query && level == LIGHT_QUERY) {
        return Err(WireError::new("light level out of range"));
    }
    Ok((seq, level))
}

fn decode_motion(p: &[u8]) -> Result<MotionCmd, WireError> {
    if p.len() != 6 {
        return Err(WireError::new("motion: wrong length"));
    }
    let mut at = 0;
    let seq = read_u16(p, &mut at)?;
    let epoch = read_u32(p, &mut at)?;
    Ok(MotionCmd { seq, epoch })
}

fn decode_mpwr_cmd(p: &[u8]) -> Result<MpwrCmd, WireError> {
    if p.len() != 3 {
        return Err(WireError::new("mpwr: wrong length"));
    }
    let mut at = 0;
    let seq = read_u16(p, &mut at)?;
    let level = p[at];
    if !matches!(level, MPWR_OFF | MPWR_ON | MPWR_QUERY) {
        return Err(WireError::new("motor power level out of range"));
    }
    Ok(MpwrCmd { seq, level })
}

fn decode_mpwr_state(p: &[u8]) -> Result<MpwrState, WireError> {
    if p.len() != 9 {
        return Err(WireError::new("mpwrst: wrong length"));
    }
    let mut at = 0;
    let seq = read_u16(p, &mut at)?;
    decode_mpwr_tail(&p[at..], seq)
}
