// The tests' `cfg(machine = "..")` is the library's machine: rtcore's build script is the one that reads it.

fn main() -> Result<(), String> {
    let machine =
        std::env::var("DEP_RTCORE_MACHINE").map_err(|e| format!("rtcore named no machine: {e}"))?;
    println!("cargo::rustc-check-cfg=cfg(machine, values(\"stewart\", \"gimbal\"))");
    println!("cargo::rustc-cfg=machine=\"{machine}\"");
    Ok(())
}
