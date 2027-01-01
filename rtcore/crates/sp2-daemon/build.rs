// The daemon's `cfg(machine = "..")` is sp2-core's: the one build script that reads the machine is there.

fn main() -> Result<(), String> {
    let machine = std::env::var("DEP_SP2_CORE_MACHINE")
        .map_err(|e| format!("sp2-core named no machine: {e}"))?;
    println!("cargo::rustc-check-cfg=cfg(machine, values(\"stewart\", \"gimbal\"))");
    println!("cargo::rustc-cfg=machine=\"{machine}\"");
    Ok(())
}
