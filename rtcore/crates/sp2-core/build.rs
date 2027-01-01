// The firmware's numbers the host mirrors, generated from the headers they are written in
// (firmware/g474/machines/stewart/machine.h for this machine's facts, firmware/g474/core/fw_cfg.h,
// fw_wire.h, fw_fan.h, fw_mpwr.h, fw_app.h), never typed:
// `OUT_DIR/fw_cfg_gen.rs`, included as `sp2_core::fw_cfg`.
//
// Only object-like `#define FW_<name> <number, or another FW_ name>` lines are read, plus the
// `WT_*` and `FW_RESET_*` enums the wire names: a hex or decimal integer (an optional C suffix),
// a float, `INT16_MIN`/`INT64_MIN`, or a chain of FW_ names. A name the headers lack, a float
// read for an integer constant, or a value that is anything else stops the build naming its
// header, name and value: a number the host would misread is not a silent copy (40.5 must not become 40).
// (The Python side's reader is host/base/fwcfg.py; this is its Rust twin for the numbers the
// engine and the wire mirror.)

use std::collections::HashMap;
use std::fmt::Write as _;
use std::path::PathBuf;

/// The headers the mirrored numbers are written in (firmware/g474/machines/stewart/, firmware/g474/core/).
const HEADERS: &[&str] = &[
    "../machines/stewart/machine.h",
    "fw_cfg.h",
    "fw_wire.h",
    "fw_fan.h",
    "fw_mpwr.h",
    "fw_app.h",
];

/// (the Rust name, the header's name, the Rust type): every firmware number sp2-core mirrors —
/// the accel and play limits `tag_grid` judges against, the silence the engine holds on, the
/// link clock's rise and rebase, the wire's vocabulary (`wire/msg.rs`, `wire/framing.rs` alias these, never type them).
const WANTED: &[(&str, &str, &str)] = &[
    ("ACCEL_LIM", "FW_ACCEL_LIM", "f64"),
    ("PLAY_DT", "FW_PLAY_DT", "f64"),
    ("Q_LO_EVEN", "FW_Q_LO_EVEN", "f64"),
    ("Q_HI_EVEN", "FW_Q_HI_EVEN", "f64"),
    ("USB_QUIET", "FW_USB_QUIET", "f64"),
    ("RISE", "FW_RISE", "f64"),
    ("PLAY_REBASE", "FW_PLAY_REBASE", "f64"),
    ("GEAR_RATIO", "FW_RATIO", "f64"),
    ("MAX_TURNS", "FW_MAX_TURNS", "i16"),
    ("NO_TURN", "FW_NO_TURN", "i16"),
    ("NONE_US", "FW_NONE_US", "i64"),
    ("FAN_LEVEL_MAX", "FW_FAN_LEVEL_MAX", "u16"),
    ("LIGHT_LEVEL_MAX", "FW_LIGHT_LEVEL_MAX", "u16"),
    ("CURRENT_DEFAULT", "FW_CURRENT_MA_DEFAULT", "u16"),
    ("FAN_QUERY", "FW_FAN_QUERY", "u16"),
    ("LIGHT_QUERY", "FW_LIGHT_QUERY", "u16"),
    ("ST_CLEARABLE", "FW_ST_CLEARABLE", "u8"),
    ("ST_PINGS", "FW_ST_PINGS", "u8"),
    ("ST_BACK_SHIFT", "FW_ST_BACK_SHIFT", "u8"),
    ("MPWR_OFF", "FW_MPWR_OFF", "u8"),
    ("MPWR_ON", "FW_MPWR_ON", "u8"),
    ("MPWR_QUERY", "FW_MPWR_QUERY", "u8"),
    ("MAX_FRAME", "FW_MAX_FRAME", "usize"),
    ("MAX_TEXT", "FW_MAX_TEXT", "usize"),
    ("AUX_TEXT", "FW_AUX_TEXT", "usize"),
    ("BUSES", "FW_BUSES", "usize"),
];

fn strip_comments(text: &str) -> String {
    let mut out = String::with_capacity(text.len());
    let mut rest = text;
    while let Some(i) = rest.find("/*") {
        out.push_str(&rest[..i]);
        match rest[i..].find("*/") {
            Some(j) => rest = &rest[i + j + 2..],
            None => return out,
        }
    }
    out.push_str(rest);
    out
}

/// A header number as the build resolves it: an integer, a float, or a type's minimum written
/// as `INT16_MIN`/`INT64_MIN` in the header.
enum Num {
    Int(i64),
    Float(f64),
    Min16,
    Min64,
}

/// A C integer literal: decimal or hex, an optional sign and suffix (`0xFFFFU`, `0U`).
fn parse_int(t: &str) -> Option<i64> {
    let t = t.trim_end_matches(['u', 'U', 'l', 'L']);
    let (neg, rest) = match t.strip_prefix('-') {
        Some(r) => (true, r),
        None => (false, t),
    };
    let v = match rest.strip_prefix("0x").or_else(|| rest.strip_prefix("0X")) {
        Some(hex) => i64::from_str_radix(hex, 16).ok()?,
        None => rest.parse::<i64>().ok()?,
    };
    Some(if neg { -v } else { v })
}

fn is_fw_name(t: &str) -> bool {
    t.starts_with("FW_") && t.chars().all(|ch| ch.is_ascii_alphanumeric() || ch == '_')
}

/// `c_name`'s value in the merged defines, following FW_ chains (the header's floats are doubles):
/// the number, and the name it was finally read under — the name whose header `main` looks up for
/// `emit`'s errors.
fn resolve(defs: &HashMap<String, String>, c_name: &str) -> Result<(Num, String), String> {
    let mut name = c_name.to_string();
    for _ in 0..8 {
        let raw = defs
            .get(&name)
            .ok_or_else(|| format!("{name} is not defined in the firmware headers"))?;
        let mut t = raw.trim();
        if let Some(inner) = t.strip_prefix('(').and_then(|v| v.strip_suffix(')')) {
            let inner = inner.trim();
            if parse_int(inner).is_some() || inner.parse::<f64>().is_ok() || is_fw_name(inner) {
                t = inner;
            }
        }
        match t {
            "INT64_MIN" => return Ok((Num::Min64, name)),
            "INT16_MIN" => return Ok((Num::Min16, name)),
            _ => {}
        }
        if let Some(v) = parse_int(t) {
            return Ok((Num::Int(v), name));
        }
        if let Ok(v) = t.parse::<f64>() {
            return Ok((Num::Float(v), name));
        }
        if is_fw_name(t) {
            name = t.to_string();
        } else {
            return Err(format!(
                "{c_name} is `{t}` in the headers: not a number or another FW_ name"
            ));
        }
    }
    Err(format!("{c_name} is defined through itself in the headers"))
}

/// The literal for `num` under Rust type `ty`, under the header and name it was read from: a
/// float (or a type minimum) under a type that is not its own stops the build naming all three —
/// emitting `40.5 as u8` would silently make 40 of it.
fn emit(num: &Num, ty: &str, header: &str, name: &str) -> Result<String, String> {
    match num {
        Num::Min64 if ty == "i64" => Ok("i64::MIN".to_string()),
        Num::Min16 if ty == "i16" => Ok("i16::MIN".to_string()),
        Num::Min64 => Err(format!(
            "{header}: {name} is INT64_MIN in the headers: a {ty} constant cannot take it"
        )),
        Num::Min16 => Err(format!(
            "{header}: {name} is INT16_MIN in the headers: a {ty} constant cannot take it"
        )),
        Num::Int(v) if ty == "f64" => Ok(format!("{v}.0")),
        Num::Int(v) => Ok(v.to_string()),
        Num::Float(v) if ty == "f64" => Ok(format!("{v:?}")),
        Num::Float(v) => Err(format!(
            "{header}: {name} is {v:?} in the headers: a {ty} constant cannot take a float value"
        )),
    }
}

/// The members of the `enum { ... }` in `text` whose first member is `first`:
/// (name, written value) in order; an `Err` when no such enum is there.
fn enum_members(text: &str, first: &str) -> Result<Vec<(String, Option<String>)>, String> {
    let mut rest = text;
    while let Some(at) = rest.find("enum") {
        let body = &rest[at + 4..];
        let Some(open) = body.find('{') else {
            break;
        };
        let Some(close) = body[open..].find('}') else {
            break;
        };
        let block = &body[open + 1..open + close];
        let items: Vec<(String, Option<String>)> = block
            .split(',')
            .map(|s| s.trim())
            .filter(|s| !s.is_empty())
            .map(|s| match s.split_once('=') {
                Some((n, v)) => (n.trim().to_string(), Some(v.trim().to_string())),
                None => (s.to_string(), None),
            })
            .collect();
        if items.first().is_some_and(|(n, _)| n == first) {
            return Ok(items);
        }
        rest = &body[open + close + 1..];
    }
    Err(format!("no enum starting {first} in the firmware headers"))
}

fn main() -> Result<(), String> {
    let manifest = PathBuf::from(std::env::var("CARGO_MANIFEST_DIR").map_err(|e| e.to_string())?);
    let core = manifest.join("../../../firmware/g474/core");
    let mut defs: HashMap<String, String> = HashMap::new();
    let mut origins: HashMap<String, String> = HashMap::new();
    let mut texts: HashMap<&str, String> = HashMap::new();
    for file in HEADERS {
        let header = core.join(file);
        println!("cargo:rerun-if-changed={}", header.display());
        let text =
            std::fs::read_to_string(&header).map_err(|e| format!("{}: {e}", header.display()))?;
        let clean = strip_comments(&text);
        for line in clean.lines() {
            let Some(rest) = line.strip_prefix("#define ") else {
                continue;
            };
            let mut parts = rest.trim().splitn(2, char::is_whitespace);
            let (Some(name), Some(value)) = (parts.next(), parts.next()) else {
                continue;
            };
            if name.contains('(') {
                continue; // a function-like macro, not a number
            }
            let value = value.split("//").next().unwrap_or("").trim();
            defs.insert(name.to_string(), value.to_string());
            if let Some(other) = origins.insert(name.to_string(), file.to_string()) {
                if other != *file {
                    return Err(format!("{name} is defined in both {other} and {file}"));
                }
            }
        }
        texts.insert(file, clean);
    }
    let mut out =
        String::from("// Generated by build.rs from firmware/g474/core headers. Do not edit.\n");
    for (rust, c, ty) in WANTED {
        let (num, term) = resolve(&defs, c)?;
        let header = origins
            .get(&term)
            .ok_or_else(|| format!("{c} resolves to {term}, which no header defined"))?;
        writeln!(
            out,
            "pub const {rust}: {ty} = {};",
            emit(&num, ty, header, &term)?
        )
        .map_err(|e| e.to_string())?;
    }
    // The wire's message types (`WT_*` in fw_wire.h): `T_<name>` as the wire module names them.
    let wire = texts.get("fw_wire.h").ok_or("fw_wire.h was not read")?;
    let mut next: i64 = -1;
    for (name, value) in enum_members(wire, "WT_NONE")? {
        if let Some(v) = &value {
            next =
                parse_int(v).ok_or_else(|| format!("{name} = {v} in fw_wire.h: not an integer"))?;
        } else {
            next += 1;
        }
        let short = name
            .strip_prefix("WT_")
            .ok_or_else(|| format!("{name} in fw_wire.h is not a WT_ name"))?;
        writeln!(out, "pub const T_{short}: u8 = {next};").map_err(|e| e.to_string())?;
    }
    // How many reset reasons fw_app.h names: the host refuses a HEALTH reset code past them.
    let app = texts.get("fw_app.h").ok_or("fw_app.h was not read")?;
    let resets = enum_members(app, "FW_RESET_POWER")?;
    writeln!(out, "pub const RESET_COUNT: u8 = {};", resets.len()).map_err(|e| e.to_string())?;
    let dest =
        PathBuf::from(std::env::var("OUT_DIR").map_err(|e| e.to_string())?).join("fw_cfg_gen.rs");
    std::fs::write(&dest, out).map_err(|e| format!("{}: {e}", dest.display()))
}

#[cfg(test)]
mod tests {
    #![allow(clippy::unwrap_used, clippy::expect_used, clippy::panic)]

    use super::*;

    /// A float under an integer type stops the build naming its header, its name and its value:
    /// `#define FW_X 40.5` must never silently become the integer constant 40.
    #[test]
    fn a_float_for_an_integer_constant_is_an_error_naming_header_name_and_value() {
        let mut defs: HashMap<String, String> = HashMap::new();
        defs.insert("FW_X".to_string(), "40.5".to_string());
        let (num, name) = resolve(&defs, "FW_X").unwrap();
        let err = emit(&num, "u8", "fw_cfg.h", &name).unwrap_err();
        assert!(err.contains("fw_cfg.h"), "{err}");
        assert!(err.contains("FW_X"), "{err}");
        assert!(err.contains("40.5"), "{err}");
        assert_eq!(emit(&num, "f64", "fw_cfg.h", &name).unwrap(), "40.5");
        defs.insert("FW_Y".to_string(), "40".to_string());
        let (num, name) = resolve(&defs, "FW_Y").unwrap();
        assert_eq!(emit(&num, "u8", "fw_cfg.h", &name).unwrap(), "40");
    }
}
