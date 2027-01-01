//! The firmware's HEALTH frame (`fw_wire_health`, compiled for the machine of this build) is the one the host's codec reads and writes: the same
//! tails, byte for byte.
#![allow(clippy::unwrap_used, clippy::expect_used)]

use std::path::PathBuf;
use std::process::Command;

use sp2_core::wire::{Decoder, WireMsg, cobs_decode, encode};

#[test]
fn the_boards_health_frame_is_the_hosts() {
    let firmware = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../../firmware");
    let machine = if cfg!(machine = "gimbal") {
        "gimbal"
    } else {
        "stewart"
    };
    let dir = PathBuf::from(env!("CARGO_TARGET_TMPDIR"));
    let (source, exe) = (dir.join("health.c"), dir.join("health"));
    std::fs::write(
        &source,
        "#include <stdio.h>\n#include \"fw_wire.h\"\n\
         int main(void) { static fw_health_t h; uint8_t out[2 * FW_MAX_FRAME]; \
         fwrite(out, 1, fw_wire_health(out, 0, &h), stdout); return 0; }\n",
    )
    .unwrap();
    let built = Command::new("cc")
        .args(["-std=c99", "-D_DEFAULT_SOURCE"])
        .arg("-I")
        .arg(firmware.join("g474/core"))
        .arg("-I")
        .arg(firmware.join("common"))
        .arg("-I")
        .arg(firmware.join("g474/machines").join(machine))
        .arg(firmware.join("g474/core/fw_wire.c"))
        .arg(&source)
        .arg("-o")
        .arg(&exe)
        .arg("-lm")
        .status()
        .unwrap();
    assert!(built.success());
    let frame = Command::new(&exe).output().unwrap().stdout;
    let msg = Decoder::new()
        .feed(&frame)
        .pop()
        .expect("the board's frame is not read");
    assert!(
        matches!(&msg, WireMsg::Health(h) if h.mpwr.is_some() && h.tgt.is_some()),
        "{msg:?}"
    );
    assert_eq!(encode(&msg).unwrap(), frame);
    // (the payload: less the type byte and the CRC)
    let payload = cobs_decode(&frame[..frame.len() - 1]).unwrap().len() - 3;
    assert_eq!(payload, if cfg!(machine = "gimbal") { 124 } else { 257 });
}
