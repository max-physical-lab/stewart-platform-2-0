//! Encoder for all PC <-> G474 wire frames (`hwc/motor/wire.py`).

use crate::AXES;
use crate::machine::wire_rad;

use super::diag::encode_diag;
use super::framing::{WireError, frame};
use super::health::{encode_fan_tail, encode_health_body, encode_mpwr_tail};
use super::msg::*;

pub(crate) fn to_us(t: f64) -> Result<i64, WireError> {
    if !t.is_finite() {
        return Ok(NONE_US);
    }
    let scaled = (t * 1e6).round_ties_even();
    // Reject values that would saturate into i64::MAX or collide with NONE_US (i64::MIN).
    const MIN_US: f64 = -9_000_000_000_000_000_000.0;
    const MAX_US: f64 = 9_000_000_000_000_000_000.0;
    if !(MIN_US..=MAX_US).contains(&scaled) {
        return Err(WireError::new("timestamp out of i64 microsecond range"));
    }
    Ok(scaled as i64)
}

fn to_f32_finite(v: f64) -> Result<f32, WireError> {
    if !v.is_finite() {
        return Err(WireError::new("expected finite f32 angle"));
    }
    let f = v as f32;
    if !f.is_finite() {
        return Err(WireError::new("angle overflows f32"));
    }
    Ok(f)
}

pub(crate) fn to_f32_opt_nan(v: f64) -> Result<f32, WireError> {
    if v.is_nan() {
        return Ok(f32::NAN);
    }
    to_f32_finite(v)
}

fn push_text(s: Option<&str>, out: &mut Vec<u8>) {
    let raw = s.unwrap_or("").as_bytes();
    let mut len = raw.len().min(MAX_TEXT);
    while len > 0 && std::str::from_utf8(&raw[..len]).is_err() {
        len -= 1;
    }
    out.push(len as u8);
    out.extend_from_slice(&raw[..len]);
}

pub fn encode(msg: &WireMsg) -> Result<Vec<u8>, WireError> {
    match msg {
        WireMsg::Target(t) => encode_target(t),
        WireMsg::Power(p) => encode_power(p),
        WireMsg::Config(c) => encode_config(c),
        WireMsg::Origin(o) => encode_origin(o),
        WireMsg::Aux(a) => encode_aux(T_AUX, a.seq, &a.text),
        WireMsg::AuxLine(a) => encode_aux(T_AUXLINE, a.seq, &a.text),
        WireMsg::Fan(f) => encode_fan_cmd(f),
        WireMsg::FanState(f) => encode_fan_state(f),
        WireMsg::Light(l) => encode_light(T_LIGHT, l.seq, l.level, true),
        WireMsg::LightState(l) => encode_light(T_LIGHTST, l.seq, l.level, false),
        WireMsg::Motion(m) => {
            let mut p = [0u8; 6];
            p[0..2].copy_from_slice(&m.seq.to_le_bytes());
            p[2..6].copy_from_slice(&m.epoch.to_le_bytes());
            frame(T_MOTION, &p)
        }
        WireMsg::Mpwr(m) => encode_mpwr_cmd(m),
        WireMsg::MpwrState(m) => encode_mpwr_state(m),
        WireMsg::Status(s) => encode_status(s),
        WireMsg::Reply(r) => encode_reply(r),
        WireMsg::Health(h) => frame(T_HEALTH, &encode_health_body(h)?),
        WireMsg::FollowDiag(d) => encode_diag(d),
    }
}

fn encode_target(msg: &Target) -> Result<Vec<u8>, WireError> {
    let mut p = Vec::with_capacity(8 + 4 * AXES);
    p.extend_from_slice(&to_us(msg.tag_s)?.to_le_bytes());
    for &q in &msg.q {
        p.extend_from_slice(&to_f32_finite(wire_rad(q))?.to_le_bytes());
    }
    frame(T_TARGET, &p)
}

fn encode_power(msg: &PowerCmd) -> Result<Vec<u8>, WireError> {
    let mut p = Vec::with_capacity(4);
    p.extend_from_slice(&msg.seq.to_le_bytes());
    p.push(msg.action as u8);
    if msg.action == PowerAction::Reboot {
        let Some(leg) = msg.leg else {
            return Err(WireError::new(format!(
                "power reboot needs leg 0-{}",
                AXES - 1
            )));
        };
        if usize::from(leg) >= AXES {
            return Err(WireError::new(format!(
                "power reboot leg {leg} out of range"
            )));
        }
        p.push(leg);
    } else if msg.leg.is_some() {
        return Err(WireError::new("power action takes no leg"));
    }
    frame(T_POWER, &p)
}

fn encode_config(msg: &ConfigCmd) -> Result<Vec<u8>, WireError> {
    let mut p = Vec::with_capacity(3 + 10 * AXES);
    p.extend_from_slice(&msg.seq.to_le_bytes());
    p.extend_from_slice(&msg.addr);
    for &s in &msg.sign {
        p.push(s as u8);
    }
    for &t in &msg.turns {
        p.extend_from_slice(&t.to_le_bytes());
    }
    for &c in &msg.current {
        p.extend_from_slice(&c.to_le_bytes());
    }
    if let Some(q_ref) = msg.q_ref
        && q_ref.iter().any(Option::is_some)
    {
        let mut mask = 0u8;
        for (i, x) in q_ref.iter().enumerate() {
            if let Some(v) = x {
                if !v.is_finite() || f64::from(*v).abs() > qref_max(i) {
                    return Err(WireError::new("config q_ref out of range"));
                }
                mask |= 1 << i;
            }
        }
        p.push(mask);
        for x in q_ref {
            p.extend_from_slice(&x.unwrap_or(0.0).to_le_bytes());
        }
    }
    frame(T_CONFIG, &p)
}

fn encode_origin(msg: &OriginCmd) -> Result<Vec<u8>, WireError> {
    let mut p = Vec::with_capacity(2 + 2 * AXES);
    p.extend_from_slice(&msg.seq.to_le_bytes());
    for &t in &msg.turns {
        p.extend_from_slice(&t.to_le_bytes());
    }
    frame(T_ORIGIN, &p)
}

fn encode_aux(kind: u8, seq: u16, text: &str) -> Result<Vec<u8>, WireError> {
    if !aux_body_ok(text) {
        return Err(WireError::new("aux line invalid"));
    }
    let bytes = text.as_bytes();
    let mut p = Vec::with_capacity(3 + bytes.len());
    p.extend_from_slice(&seq.to_le_bytes());
    p.push(bytes.len() as u8);
    p.extend_from_slice(bytes);
    frame(kind, &p)
}

fn encode_fan_cmd(msg: &FanCmd) -> Result<Vec<u8>, WireError> {
    if msg.level > FAN_LEVEL_MAX && msg.level != FAN_QUERY {
        return Err(WireError::new(format!(
            "fan level {}: 0-{FAN_LEVEL_MAX}, or {FAN_QUERY} to only ask",
            msg.level
        )));
    }
    let mut p = [0u8; 4];
    p[0..2].copy_from_slice(&msg.seq.to_le_bytes());
    p[2..4].copy_from_slice(&msg.level.to_le_bytes());
    frame(T_FAN, &p)
}

fn encode_fan_state(msg: &FanState) -> Result<Vec<u8>, WireError> {
    let mut p = Vec::with_capacity(9);
    p.extend_from_slice(&msg.seq.to_le_bytes());
    encode_fan_tail(*msg, &mut p)?;
    frame(T_FANST, &p)
}

fn encode_light(kind: u8, seq: u16, level: u16, allow_query: bool) -> Result<Vec<u8>, WireError> {
    if level > LIGHT_LEVEL_MAX && !(allow_query && level == LIGHT_QUERY) {
        return Err(WireError::new("light level out of range"));
    }
    let mut p = [0u8; 4];
    p[0..2].copy_from_slice(&seq.to_le_bytes());
    p[2..4].copy_from_slice(&level.to_le_bytes());
    frame(kind, &p)
}

fn encode_mpwr_cmd(msg: &MpwrCmd) -> Result<Vec<u8>, WireError> {
    if !matches!(msg.level, MPWR_OFF | MPWR_ON | MPWR_QUERY) {
        return Err(WireError::new("motor power level out of range"));
    }
    let mut p = [0u8; 3];
    p[0..2].copy_from_slice(&msg.seq.to_le_bytes());
    p[2] = msg.level;
    frame(T_MPWR, &p)
}

fn encode_mpwr_state(msg: &MpwrState) -> Result<Vec<u8>, WireError> {
    let mut p = Vec::with_capacity(9);
    p.extend_from_slice(&msg.seq.to_le_bytes());
    encode_mpwr_tail(*msg, &mut p);
    frame(T_MPWRST, &p)
}

fn encode_status(msg: &StatusMsg) -> Result<Vec<u8>, WireError> {
    let st = &msg.status;
    let mut flags = u8::from(st.clearable);
    if let Some(mask) = st.back_mask {
        if mask & !QOK_ALL != 0 {
            return Err(WireError::new(format!(
                "status back_mask has bits above leg {}",
                AXES - 1
            )));
        }
        flags |= ST_PINGS | (mask << ST_BACK_SHIFT);
    }
    let mut p = Vec::with_capacity(28 + 13 * AXES + 5 + 1 + MAX_TEXT);
    p.extend_from_slice(&msg.seq.to_le_bytes());
    p.push(st.state as u8);
    p.push(flags);
    p.extend_from_slice(&msg.fw.to_le_bytes());
    p.extend_from_slice(&msg.cfg.to_le_bytes());
    p.extend_from_slice(&to_us(st.now)?.to_le_bytes());
    p.extend_from_slice(&to_us(st.off)?.to_le_bytes());
    for &t in &st.t {
        p.extend_from_slice(&to_us(t)?.to_le_bytes());
    }
    for &q in &st.q {
        p.extend_from_slice(&to_f32_opt_nan(q)?.to_le_bytes());
    }
    for &d in &st.drives {
        p.push(d as u8);
    }
    p.extend_from_slice(&msg.tgt.to_le_bytes());
    p.extend_from_slice(&msg.ack.to_le_bytes());
    p.push(msg.qok);
    push_text(st.fault.as_deref(), &mut p);
    frame(T_STATUS, &p)
}

fn encode_reply(msg: &Reply) -> Result<Vec<u8>, WireError> {
    let mut p = Vec::with_capacity(4 + MAX_TEXT);
    p.extend_from_slice(&msg.seq.to_le_bytes());
    p.push(u8::from(msg.ok));
    push_text(Some(&msg.text), &mut p);
    frame(T_REPLY, &p)
}
