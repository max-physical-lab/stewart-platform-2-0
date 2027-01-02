// The daemon's machine is sp2-core's: the one build script that reads it is there. Its daemon half (rtcore/machines/<it>/daemon/) is
// compiled in as `sp2_daemon::machine` (`OUT_DIR/machine.rs`); `cfg(machine = "..")` is for tests alone.

fn main() -> Result<(), String> {
    let machine = std::env::var("DEP_SP2_CORE_MACHINE")
        .map_err(|e| format!("sp2-core named no machine: {e}"))?;
    println!("cargo::rustc-check-cfg=cfg(machine, values(\"stewart\", \"gimbal\"))");
    println!("cargo::rustc-cfg=machine=\"{machine}\"");
    let dir = std::env::var("DEP_SP2_CORE_MACHINE_DIR")
        .map_err(|e| format!("sp2-core named no machine directory: {e}"))?;
    let module = format!(
        "#[path = {:?}]\nmod {machine};\npub use {machine}::*;\n",
        std::path::Path::new(&dir).join("daemon/mod.rs")
    );
    let out = std::env::var("OUT_DIR").map_err(|e| e.to_string())?;
    let dest = std::path::Path::new(&out).join("machine.rs");
    std::fs::write(&dest, module).map_err(|e| format!("{}: {e}", dest.display()))
}
