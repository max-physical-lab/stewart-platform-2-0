// The machine this daemon is built for (`SP2_BUILD_MACHINE`, "stewart" when unset): the one place that knows where its two halves lie.
// Its firmware numbers (firmware/g474/machines/<it>/machine.h) become `OUT_DIR/fw_cfg_gen.rs`, included as `sp2_core::fw_cfg`; its Rust
// (rtcore/machines/<it>/core/) is compiled in as `sp2_core::machine` (`OUT_DIR/machine.rs`). `cfg(machine = "..")` is for tests alone.
//
// The headers are read by the C compiler: a probe program includes them as the firmware does (the machine's `machine.h` by the include path)
// and prints every number below, per axis where the header writes a function-like macro. A name the headers lack stops the build there, and a
// float under an integer constant stops it here (40.5 must not become 40).
// (The Python side's reader is hwc/motor/fwcfg.py; the enums' member names are read from the text, their values by the compiler.)

use std::fmt::Write as _;
use std::path::PathBuf;
use std::process::Command;

/// The headers the numbers are written in (firmware/g474/core/fw_cfg.h and its neighbours); the machine's own `machine.h` comes in through `fw_cfg.h`.
const HEADERS: &[&str] = &["fw_cfg.h", "fw_wire.h", "fw_fan.h", "fw_mpwr.h", "fw_app.h"];

const MACHINES: &[&str] = &["stewart", "gimbal"];

/// (the Rust name, the header's name, the Rust type): every scalar firmware number sp2-core mirrors — the play limits `tag_grid` judges against, the silence the engine holds on, the
/// link clock's rise and rebase, the wire's vocabulary (`wire/msg.rs`, `wire/framing.rs` alias these, never type them).
const WANTED: &[(&str, &str, &str)] = &[
    ("AXES", "FW_N", "usize"),
    ("BUSES", "FW_NB", "usize"),
    ("PER_BUS", "FW_PER_BUS", "usize"),
    ("F5_RPM", "FW_F5_RPM", "f64"),
    ("FAN", "FW_FAN", "bool"),
    ("LIGHT", "FW_LIGHT", "bool"),
    ("ESP", "FW_ESP", "bool"),
    ("PLAY_DT", "FW_PLAY_DT", "f64"),
    ("USB_QUIET", "FW_USB_QUIET", "f64"),
    ("RISE", "FW_RISE", "f64"),
    ("PLAY_REBASE", "FW_PLAY_REBASE", "f64"),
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
    ("ENDLESS", "FW_ENDLESS", "bool"),
];

/// The per-axis numbers (the Rust name, the C expression of axis `i`): each a `[f64; AXES]`. An envelope that is centred on where a drive's
/// coordinate is zero (`c`) is read at `c = 0`.
const PER_AXIS: &[(&str, &str)] = &[
    ("RATIO", "FW_RATIO_OF(i)"),
    ("ACCEL_LIM", "FW_ACCEL_LIM_OF(i)"),
    ("Q_LO", "FW_Q_LO_OF(i, 0.0)"),
    ("Q_HI", "FW_Q_HI_OF(i, 0.0)"),
];

/// Read when `FW_ENDLESS`: what each axis can follow (`FW_ACCEL_LIM_OF` is then the guard's threshold, over it by the wire's
/// rounding).
const ENDLESS_PER_AXIS: (&str, &str) = ("ACCEL", "FW_ACCEL_OF(i)");

/// A C literal's value as the probe printed it (`f`: a floating type, `i`: an integer) for a Rust constant of type `ty`: a float under an
/// integer type stops the build naming its macro and value.
fn emit(kind: &str, text: &str, ty: &str, name: &str) -> Result<String, String> {
    let bad = |e: &dyn std::fmt::Display| format!("{name} = {text} in the firmware headers: {e}");
    match (kind, ty) {
        (_, "f64") => Ok(format!("{:?}", text.parse::<f64>().map_err(|e| bad(&e))?)),
        ("i", "bool") => match text {
            "0" => Ok("false".to_string()),
            "1" => Ok("true".to_string()),
            _ => Err(bad(&"a flag is 0 or 1")),
        },
        ("i", _) => Ok(text.to_string()),
        _ => Err(bad(&format!("a {ty} constant cannot take a float value"))),
    }
}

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

/// The members of the `enum { ... }` in `text` whose first member is `first`:
/// names in order; an `Err` when no such enum is there.
fn enum_members(text: &str, first: &str) -> Result<Vec<String>, String> {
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
        let items: Vec<String> = block
            .split(',')
            .map(|s| s.split('=').next().unwrap_or("").trim().to_string())
            .filter(|s| !s.is_empty())
            .collect();
        if items.first().is_some_and(|n| n == first) {
            return Ok(items);
        }
        rest = &body[open + close + 1..];
    }
    Err(format!("no enum starting {first} in the firmware headers"))
}

/// Runs the C program `source` against the firmware headers as the machine's build sees them and returns what it printed.
fn probe(source: &str, include: &[PathBuf], out_dir: &std::path::Path) -> Result<String, String> {
    let c = out_dir.join("fw_probe.c");
    let exe = out_dir.join("fw_probe");
    std::fs::write(&c, source).map_err(|e| format!("{}: {e}", c.display()))?;
    let host = std::env::var("HOST").map_err(|e| e.to_string())?;
    // (the probe runs here, so the compiler is the host's, not the target's)
    let cc = std::env::var(format!("CC_{}", host.replace('-', "_")))
        .or_else(|_| std::env::var("HOST_CC"))
        .unwrap_or_else(|_| "cc".to_string());
    let mut build = Command::new(&cc);
    for dir in include {
        build.arg("-I").arg(dir);
    }
    let built = build
        .args(["-Werror", "-o"])
        .arg(&exe)
        .arg(&c)
        .arg("-lm")
        .output()
        .map_err(|e| format!("{cc}: {e}"))?;
    if !built.status.success() {
        return Err(format!(
            "{cc} could not read the firmware headers:\n{}",
            String::from_utf8_lossy(&built.stderr)
        ));
    }
    let ran = Command::new(&exe)
        .output()
        .map_err(|e| format!("{}: {e}", exe.display()))?;
    if !ran.status.success() {
        return Err(format!("the header probe failed: {}", ran.status));
    }
    String::from_utf8(ran.stdout).map_err(|e| e.to_string())
}

fn main() -> Result<(), String> {
    println!("cargo::rerun-if-env-changed=SP2_BUILD_MACHINE");
    let machine = std::env::var("SP2_BUILD_MACHINE").unwrap_or_else(|_| "stewart".to_string());
    if !MACHINES.contains(&machine.as_str()) {
        return Err(format!(
            "SP2_BUILD_MACHINE = {machine}: not one of {MACHINES:?}"
        ));
    }
    let names: Vec<String> = MACHINES.iter().map(|m| format!("\"{m}\"")).collect();
    println!(
        "cargo::rustc-check-cfg=cfg(machine, values({}))",
        names.join(", ")
    );
    println!("cargo::rustc-cfg=machine=\"{machine}\"");
    println!("cargo::metadata=machine={machine}");

    let manifest = PathBuf::from(std::env::var("CARGO_MANIFEST_DIR").map_err(|e| e.to_string())?);
    let core = manifest.join("../../../firmware/g474/core");
    assert!(
        core.join("fw_cfg.h").is_file(),
        "firmware/g474/core has no installed hwc core: run uv sync"
    );
    let machine_dir = manifest
        .join("../../../firmware/g474/machines")
        .join(&machine);
    let common = manifest.join("../../../firmware/common");
    let rust = manifest.join("../../machines").join(&machine);
    let rust = rust
        .canonicalize()
        .map_err(|e| format!("{}: {e}", rust.display()))?;
    println!("cargo::metadata=machine_dir={}", rust.display());
    // (the compiler follows the headers' own includes: any of these directories' files may be read)
    // uv.lock too: another pin may install headers older than the last build
    let pin = manifest.join("../../../uv.lock");
    for dir in [&core, &common, &machine_dir, &pin] {
        println!("cargo::rerun-if-changed={}", dir.display());
    }
    let out_dir = PathBuf::from(std::env::var("OUT_DIR").map_err(|e| e.to_string())?);

    let mut source = String::from("#include <stdio.h>\n");
    let mut texts = std::collections::HashMap::new();
    for file in HEADERS {
        let header = core.join(file);
        let text =
            std::fs::read_to_string(&header).map_err(|e| format!("{}: {e}", header.display()))?;
        texts.insert(*file, strip_comments(&text));
        writeln!(source, "#include \"{file}\"").map_err(|e| e.to_string())?;
    }
    // The wire's message types (`WT_*` in fw_wire.h): `T_<name>` as the wire module names them.
    let wire = texts.get("fw_wire.h").ok_or("fw_wire.h was not read")?;
    let types = enum_members(wire, "WT_NONE")?;
    // How many reset reasons fw_app.h names: the host refuses a HEALTH reset code past them.
    let app = texts.get("fw_app.h").ok_or("fw_app.h was not read")?;
    let resets = enum_members(app, "FW_RESET_POWER")?;

    source.push_str(
        "#define IS_FLOAT(x) _Generic((x), float: 1, double: 1, default: 0)\n\
         #define SHOW(label, x) do { if (IS_FLOAT(x)) printf(\"%s f %.17g\\n\", label, (double)(x)); \\\n\
         else printf(\"%s i %lld\\n\", label, (long long)(x)); } while (0)\n\
         int main(void) {\n",
    );
    for (rust, c, _) in WANTED {
        writeln!(source, "    SHOW(\"{rust}\", {c});").map_err(|e| e.to_string())?;
    }
    for name in &types {
        writeln!(source, "    SHOW(\"{name}\", {name});").map_err(|e| e.to_string())?;
    }
    for (rust, c) in PER_AXIS {
        writeln!(
            source,
            "    for (int i = 0; i < FW_N; i++) SHOW(\"{rust}\", {c});"
        )
        .map_err(|e| e.to_string())?;
    }
    let (rust_name, c_name) = ENDLESS_PER_AXIS;
    writeln!(
        source,
        "#if FW_ENDLESS\n    for (int i = 0; i < FW_N; i++) SHOW(\"{rust_name}\", {c_name});\n#endif"
    )
    .map_err(|e| e.to_string())?;
    source.push_str("    return 0;\n}\n");

    let printed = probe(&source, &[core, common, machine_dir], &out_dir)?;
    let read: Vec<(&str, &str, &str)> = printed
        .lines()
        .filter_map(|l| {
            let mut p = l.split(' ');
            Some((p.next()?, p.next()?, p.next()?))
        })
        .collect();
    let one = |label: &str| {
        read.iter()
            .find(|v| v.0 == label)
            .copied()
            .ok_or_else(|| format!("the header probe did not print {label}"))
    };

    let mut out =
        String::from("// Generated by build.rs from the firmware headers. Do not edit.\n");
    for (rust, c, ty) in WANTED {
        let (_, kind, text) = one(rust)?;
        writeln!(
            out,
            "pub const {rust}: {ty} = {};",
            emit(kind, text, ty, c)?
        )
        .map_err(|e| e.to_string())?;
    }
    for (rust, c) in PER_AXIS.iter().chain([&ENDLESS_PER_AXIS]) {
        let each: Vec<String> = read
            .iter()
            .filter(|v| v.0 == *rust)
            .map(|(_, kind, text)| emit(kind, text, "f64", c))
            .collect::<Result<_, _>>()?;
        if each.is_empty() {
            continue;
        }
        writeln!(
            out,
            "pub const {rust}: [f64; AXES] = [{}];",
            each.join(", ")
        )
        .map_err(|e| e.to_string())?;
    }
    for name in &types {
        let (_, kind, text) = one(name)?;
        let short = name
            .strip_prefix("WT_")
            .ok_or_else(|| format!("{name} in fw_wire.h is not a WT_ name"))?;
        writeln!(
            out,
            "pub const T_{short}: u8 = {};",
            emit(kind, text, "u8", name)?
        )
        .map_err(|e| e.to_string())?;
    }
    writeln!(out, "pub const RESET_COUNT: u8 = {};", resets.len()).map_err(|e| e.to_string())?;
    let dest = out_dir.join("fw_cfg_gen.rs");
    std::fs::write(&dest, out).map_err(|e| format!("{}: {e}", dest.display()))?;
    let module = format!(
        "#[path = {:?}]\npub mod {machine};\npub use {machine}::*;\n",
        rust.join("core/mod.rs")
    );
    let dest = out_dir.join("machine.rs");
    std::fs::write(&dest, module).map_err(|e| format!("{}: {e}", dest.display()))
}

#[cfg(test)]
mod tests {
    #![allow(clippy::unwrap_used)]

    use super::*;

    /// A float under an integer type stops the build naming its macro and value: `#define FW_X 40.5` must never silently become 40.
    #[test]
    fn a_float_for_an_integer_constant_is_an_error_naming_the_macro_and_value() {
        let err = emit("f", "40.5", "u8", "FW_X").unwrap_err();
        assert!(err.contains("FW_X") && err.contains("40.5"), "{err}");
        assert_eq!(emit("f", "40.5", "f64", "FW_X").unwrap(), "40.5");
        assert_eq!(emit("i", "40", "u8", "FW_X").unwrap(), "40");
        assert_eq!(emit("i", "40", "f64", "FW_X").unwrap(), "40.0");
        assert!(emit("i", "2", "bool", "FW_Y").is_err());
    }
}
