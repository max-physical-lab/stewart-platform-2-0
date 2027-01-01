//! HEALTH frame payload codec with additive tails.
//! Matches `host/link/wirehealth.py` and `firmware/g474/core/fw_wire.c`.

use crate::AXES;
use crate::fw_cfg::{ESP, FAN, SUPPLY_SWITCH};

use super::framing::WireError;
use super::msg::{BUSES, FAN_LEVEL_MAX, FanState, HealthMsg, MpwrState, RESET_COUNT};

// (a tail of something the machine's board does not carry, `ESP`, `FAN`, `SUPPLY_SWITCH`, is not in its frames)
const BASE_LEN: usize = 2 + 5 * 4 + 5 * AXES * 4 + 2 * BUSES;
const TAIL_RESET: usize = BASE_LEN + 5;
const TAIL_TURNS: usize = TAIL_RESET + 2 * AXES + 4;
const TAIL_AUX: usize = TAIL_TURNS + if ESP { 28 } else { 0 };
const TAIL_FAN: usize = TAIL_AUX + if FAN { 7 } else { 0 };
const TAIL_MPWR: usize = TAIL_FAN + if SUPPLY_SWITCH { 7 } else { 0 };
const TAIL_AMB: usize = TAIL_MPWR + 1 + 2 * AXES;
const TAIL_DOWN: usize = TAIL_AMB + 16;
const TAIL_QUIET: usize = TAIL_DOWN + 7;
const TAIL_TGT: usize = TAIL_QUIET + 3 * 4;

fn read_u16(b: &[u8], at: &mut usize) -> u16 {
    let v = u16::from_le_bytes([b[*at], b[*at + 1]]);
    *at += 2;
    v
}

fn read_i16(b: &[u8], at: &mut usize) -> i16 {
    let v = i16::from_le_bytes([b[*at], b[*at + 1]]);
    *at += 2;
    v
}

fn read_u32(b: &[u8], at: &mut usize) -> u32 {
    let v = u32::from_le_bytes([b[*at], b[*at + 1], b[*at + 2], b[*at + 3]]);
    *at += 4;
    v
}

fn read_u32_arr<const N: usize>(b: &[u8], at: &mut usize) -> [u32; N] {
    let mut out = [0u32; N];
    for x in &mut out {
        *x = read_u32(b, at);
    }
    out
}

pub fn encode_fan_tail(f: FanState, out: &mut Vec<u8>) -> Result<(), WireError> {
    if f.level > FAN_LEVEL_MAX || f.pm > 1000 || f.duty > 1000 {
        return Err(WireError::new("fan state out of range"));
    }
    out.extend_from_slice(&f.level.to_le_bytes());
    out.extend_from_slice(&f.pm.to_le_bytes());
    out.extend_from_slice(&f.duty.to_le_bytes());
    out.push(u8::from(f.kick));
    Ok(())
}

pub fn decode_fan_tail(b: &[u8], seq: u16) -> Result<FanState, WireError> {
    if b.len() != 7 {
        return Err(WireError::new("fan tail: wrong length"));
    }
    let mut at = 0;
    let level = read_u16(b, &mut at);
    let pm = read_u16(b, &mut at);
    let duty = read_u16(b, &mut at);
    let kick = b[at];
    if level > FAN_LEVEL_MAX || pm > 1000 || duty > 1000 || kick > 1 {
        return Err(WireError::new("fan state out of range"));
    }
    Ok(FanState {
        seq,
        level,
        pm,
        duty,
        kick: kick != 0,
    })
}

pub fn encode_mpwr_tail(s: MpwrState, out: &mut Vec<u8>) {
    out.push(u8::from(s.on));
    out.extend_from_slice(&s.ms.to_le_bytes());
    out.extend_from_slice(&s.dwell_ms.to_le_bytes());
}

pub fn decode_mpwr_tail(b: &[u8], seq: u16) -> Result<MpwrState, WireError> {
    if b.len() != 7 {
        return Err(WireError::new("mpwr tail: wrong length"));
    }
    let on = b[0];
    if on > 1 {
        return Err(WireError::new("motor supply state out of range"));
    }
    let mut at = 1;
    let ms = read_u32(b, &mut at);
    let dwell_ms = read_u16(b, &mut at);
    Ok(MpwrState {
        seq,
        on: on != 0,
        ms,
        dwell_ms,
    })
}

pub fn encode_health_body(msg: &HealthMsg) -> Result<Vec<u8>, WireError> {
    let mut out = Vec::with_capacity(TAIL_TGT);
    out.extend_from_slice(&msg.seq.to_le_bytes());
    for v in [
        msg.f5_deferred,
        msg.f5_clipped,
        msg.stray,
        msg.bad_crc,
        msg.tx_refused,
    ] {
        out.extend_from_slice(&v.to_le_bytes());
    }
    for arr in [msg.asks, msg.misses, msg.skips, msg.slips, msg.giveups] {
        for v in arr {
            out.extend_from_slice(&v.to_le_bytes());
        }
    }
    out.extend_from_slice(&msg.tec);
    out.extend_from_slice(&msg.rec);
    encode_tails(msg, &mut out)?;
    Ok(out)
}

fn encode_tails(msg: &HealthMsg, out: &mut Vec<u8>) -> Result<(), WireError> {
    let (Some(reset), Some(up_ms)) = (msg.reset, msg.up_ms) else {
        return Ok(());
    };
    out.push(reset);
    out.extend_from_slice(&up_ms.to_le_bytes());
    let (Some(turns), Some(turns_crc)) = (msg.turns, msg.turns_crc) else {
        return Ok(());
    };
    for t in turns {
        out.extend_from_slice(&t.to_le_bytes());
    }
    out.extend_from_slice(&turns_crc.to_le_bytes());
    if ESP {
        let Some(aux) = msg.aux else {
            return Ok(());
        };
        for v in aux {
            out.extend_from_slice(&v.to_le_bytes());
        }
    }
    if FAN {
        let Some(fan) = msg.fan else {
            return Ok(());
        };
        encode_fan_tail(fan, out)?;
    }
    if SUPPLY_SWITCH {
        let Some(mpwr) = msg.mpwr else {
            return Ok(());
        };
        encode_mpwr_tail(mpwr, out);
    }
    let Some(amb) = msg.ambiguous else {
        return Ok(());
    };
    let mut mask = 0u8;
    for (i, d) in amb.iter().enumerate() {
        if d.is_some() {
            mask |= 1 << i;
        }
    }
    out.push(mask);
    for d in amb {
        out.extend_from_slice(&d.unwrap_or(0).to_le_bytes());
    }
    let Some(down) = msg.down else {
        return Ok(());
    };
    for v in down {
        out.extend_from_slice(&v.to_le_bytes());
    }
    if let Some((begun, quiet_now, max_ms)) = msg.quiet {
        out.extend_from_slice(&begun.to_le_bytes());
        out.push(quiet_now);
        out.extend_from_slice(&max_ms.to_le_bytes());
        if let Some(tgt) = msg.tgt {
            for count in tgt {
                out.extend_from_slice(&count.to_le_bytes());
            }
        }
    }
    Ok(())
}

pub fn decode_health_body(p: &[u8]) -> Result<HealthMsg, WireError> {
    const VALID_LENS: [usize; 10] = [
        BASE_LEN, TAIL_RESET, TAIL_TURNS, TAIL_AUX, TAIL_FAN, TAIL_MPWR, TAIL_AMB, TAIL_DOWN,
        TAIL_QUIET, TAIL_TGT,
    ];
    if !VALID_LENS.contains(&p.len()) {
        return Err(WireError::new("health: wrong length"));
    }
    let mut at = 0;
    let seq = read_u16(p, &mut at);
    let f5_deferred = read_u32(p, &mut at);
    let f5_clipped = read_u32(p, &mut at);
    let stray = read_u32(p, &mut at);
    let bad_crc = read_u32(p, &mut at);
    let tx_refused = read_u32(p, &mut at);
    let asks = read_u32_arr::<AXES>(p, &mut at);
    let misses = read_u32_arr::<AXES>(p, &mut at);
    let skips = read_u32_arr::<AXES>(p, &mut at);
    let slips = read_u32_arr::<AXES>(p, &mut at);
    let giveups = read_u32_arr::<AXES>(p, &mut at);
    let tec: [u8; BUSES] = core::array::from_fn(|i| p[at + i]);
    let rec: [u8; BUSES] = core::array::from_fn(|i| p[at + BUSES + i]);
    at += 2 * BUSES;

    let (reset, up_ms) = if p.len() >= TAIL_RESET {
        let r = p[at];
        at += 1;
        if r >= RESET_COUNT {
            return Err(WireError::new("health: reset cause out of range"));
        }
        (Some(r), Some(read_u32(p, &mut at)))
    } else {
        (None, None)
    };
    let (turns, turns_crc) = if p.len() >= TAIL_TURNS {
        let mut t = [0i16; AXES];
        for x in &mut t {
            *x = read_i16(p, &mut at);
        }
        (Some(t), Some(read_u32(p, &mut at)))
    } else {
        (None, None)
    };
    let aux = if ESP && p.len() >= TAIL_AUX {
        Some(read_u32_arr::<7>(p, &mut at))
    } else {
        None
    };
    let fan = if FAN && p.len() >= TAIL_FAN {
        let f = decode_fan_tail(&p[at..at + 7], 0)?;
        at += 7;
        Some(f)
    } else {
        None
    };
    let mpwr = if SUPPLY_SWITCH && p.len() >= TAIL_MPWR {
        let m = decode_mpwr_tail(&p[at..at + 7], 0)?;
        at += 7;
        Some(m)
    } else {
        None
    };
    let ambiguous = if p.len() >= TAIL_AMB {
        let mask = p[at];
        at += 1;
        let mut amb = [None; AXES];
        for (i, slot) in amb.iter_mut().enumerate() {
            let tenths = read_i16(p, &mut at);
            if (mask >> i) & 1 != 0 {
                *slot = Some(tenths);
            }
        }
        Some(amb)
    } else {
        None
    };
    let down = if p.len() >= TAIL_DOWN {
        Some(read_u32_arr::<4>(p, &mut at))
    } else {
        None
    };
    let quiet = if p.len() >= TAIL_QUIET {
        let begun = read_u32(p, &mut at);
        let quiet_now = p[at];
        at += 1;
        let max_ms = read_u16(p, &mut at);
        Some((begun, quiet_now, max_ms))
    } else {
        None
    };
    let tgt = (p.len() == TAIL_TGT).then(|| read_u32_arr::<3>(p, &mut at));

    Ok(HealthMsg {
        seq,
        f5_deferred,
        f5_clipped,
        stray,
        bad_crc,
        tx_refused,
        tec,
        rec,
        asks,
        misses,
        skips,
        slips,
        giveups,
        reset,
        up_ms,
        turns,
        turns_crc,
        aux,
        fan,
        mpwr,
        ambiguous,
        down,
        quiet,
        tgt,
    })
}
