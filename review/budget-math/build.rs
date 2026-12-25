use std::process::Command;
fn main() {
    let (out, fw) = (std::env::var("OUT_DIR").unwrap(), "../../firmware/g474/core");
    let run = |c: &mut Command| assert!(c.status().unwrap().success());
    let src = ["judge.c".to_string(), format!("{fw}/fw_admit.c"), format!("{fw}/fw_play.c")];
    let objs: Vec<String> = src.iter().enumerate().map(|(k, s)| {
        let o = format!("{out}/{k}.o");
        run(Command::new("cc").args(["-O2", "-I", fw, "-c", s, "-o", &o]));
        println!("cargo:rerun-if-changed={s}");
        o
    }).collect();
    run(Command::new("ar").arg("rcs").arg(format!("{out}/libjudge.a")).args(&objs));
    println!("cargo:rustc-link-search={out}");
    println!("cargo:rustc-link-lib=static=judge");
    println!("cargo:rustc-link-lib=m");
}
