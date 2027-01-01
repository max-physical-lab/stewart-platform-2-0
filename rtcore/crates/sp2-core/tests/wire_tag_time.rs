//! `tag_time` is exactly the time a TARGET's tag reads back as (`host/link/wire.py tag_time`; max-physical-lab/stewart-platform-2-0#1433).
#![cfg(machine = "stewart")]
#![allow(clippy::unwrap_used, clippy::panic)]

use sp2_core::AXES;
use sp2_core::wire::{Target, WireMsg, decode, encode, tag_time};

fn read_back(tag_s: f64) -> f64 {
    let frame = encode(&WireMsg::Target(Target {
        tag_s,
        q: [0.0; AXES],
    }))
    .unwrap();
    match decode(&frame[..frame.len() - 1]).unwrap() {
        WireMsg::Target(t) => t.tag_s,
        other => panic!("not a TARGET: {other:?}"),
    }
}

#[test]
fn tag_time_is_the_time_the_wire_reads_back() {
    let mut x: u64 = 0x9E37_79B9_7F4A_7C15;
    for k in 0..2000 {
        x = x
            .wrapping_mul(6364136223846793005)
            .wrapping_add(1442695040888963407);
        let t = 30.0 + (x >> 11) as f64 / (1u64 << 53) as f64 * 1e4;
        assert_eq!(tag_time(t).to_bits(), read_back(t).to_bits(), "{k}: {t}");
        assert_eq!(
            tag_time(tag_time(t)).to_bits(),
            tag_time(t).to_bits(),
            "idempotent {k}"
        );
    }
    // Ties go to the even microsecond, as Python's round does: 0.5 us and 1.5 us.
    assert_eq!(tag_time(0.5e-6).to_bits(), read_back(0.5e-6).to_bits());
    assert_eq!(tag_time(1.5e-6).to_bits(), read_back(1.5e-6).to_bits());
    assert_eq!(tag_time(0.0), 0.0);
}

#[test]
fn a_time_the_wire_refuses_is_returned_as_it_is() {
    assert_eq!(tag_time(1e15), 1e15);
    assert!(tag_time(f64::NAN).is_nan());
}
