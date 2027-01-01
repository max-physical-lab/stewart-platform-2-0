//! Regression tests for Phase 1 review findings: non-finite/negative guards,
//! wire integer/float overflow checks, ST_PINGS/back_mask, UTF-8 truncation,
//! invalid q_ref masks, and all 9 HEALTH tail layouts.
#![cfg(machine = "stewart")]
#![allow(clippy::unwrap_used, clippy::expect_used, clippy::panic)]

use sp2_core::AXES;
use sp2_core::clock::ClockModel;
use sp2_core::safety::{AccelGuard, SourceLabel, SourceSwitch, check_jump, ramp, settle};
use sp2_core::wire::*;

#[test]
fn accel_guard_rejects_nan_timestamp_without_blinding() {
    let mut g = AccelGuard::new();
    let q0 = [0.0; AXES];
    assert!(g.push(1.0, &q0).is_ok());
    assert!(g.push(f64::NAN, &q0).is_err());
    assert!(g.push(f64::INFINITY, &q0).is_err());

    // Guard must still detect a violent step after rejecting NaN timestamps.
    let mut q_bad = q0;
    q_bad[0] = 0.5f64.to_radians();
    assert!(g.push(1.00125, &q0).is_ok());
    assert!(g.push(1.00250, &q_bad).is_err());
}

#[test]
fn check_jump_handles_low_and_non_finite_rates_without_panic() {
    let q = [0.0; AXES];
    let reads = [0.0; AXES];
    assert!(check_jump(&q, Some((&q, 0.0)), &reads, 0.05, 20.0).is_ok());
    assert!(check_jump(&q, Some((&q, 0.0)), &reads, 0.05, 0.0).is_ok());
    assert!(check_jump(&q, Some((&q, 0.0)), &reads, 0.05, f64::NAN).is_ok());
    assert!(check_jump(&q, Some((&q, 0.0)), &reads, f64::NAN, 800.0).is_err());
}

#[test]
fn level_ramp_settle_and_switch_ignore_non_finite_dt_or_rate() {
    let cur = Some([0.1; AXES]);
    let want = Some([0.2; AXES]);
    let vel = Some([0.05; AXES]);

    assert_eq!(ramp(cur, want, f64::NAN, vel), (cur, vel));
    assert_eq!(ramp(cur, want, 0.0, vel), (cur, vel));
    assert_eq!(ramp(cur, want, -1.0, vel), (cur, vel));
    assert_eq!(settle(cur, f64::NAN, vel), (cur, vel));
    assert_eq!(settle(cur, -0.01, vel), (cur, vel));

    let mut sw_bad = SourceSwitch::new(f64::NAN);
    let lbl = SourceLabel {
        is_mode: true,
        pose_known: true,
    };
    let q1 = sw_bad.step([0.1; AXES], lbl, true, f64::NAN);
    assert!(q1.iter().all(|v| v.is_finite()));

    let mut sw_neg = SourceSwitch::new(-10.0);
    let q2 = sw_neg.step([0.2; AXES], lbl, true, 1.0);
    assert!(q2.iter().all(|v| v.is_finite()));
}

#[test]
fn clock_model_ignores_non_finite_samples_and_pings() {
    let mut clk = ClockModel::new(200e-6, 1.0);
    clk.sample(1.0, 10.0, Some(0.0));
    let before = clk.theta;
    clk.sample(f64::NAN, 11.0, None);
    clk.sample(f64::INFINITY, 11.0, None);
    clk.ping(f64::NAN, 1.01, 10.0);
    clk.ping(1.0, f64::INFINITY, 10.0);
    assert_eq!(clk.theta, before);
}

#[test]
fn wire_encode_rejects_timestamp_and_f32_overflow() {
    let huge_tag = WireMsg::Target(Target {
        tag_s: 1e15,
        q: [0.0; AXES],
    });
    assert!(encode(&huge_tag).is_err());

    let huge_q = WireMsg::Target(Target {
        tag_s: 1.0,
        q: [1e40, 0.0, 0.0, 0.0, 0.0, 0.0],
    });
    assert!(encode(&huge_q).is_err());

    let inf_q = WireMsg::Target(Target {
        tag_s: 1.0,
        q: [f64::INFINITY, 0.0, 0.0, 0.0, 0.0, 0.0],
    });
    assert!(encode(&inf_q).is_err());
}

#[test]
fn wire_status_pings_back_mask_and_utf8_truncation() {
    let mut st = StatusMsg {
        seq: 7,
        status: Status {
            t: [1.0; AXES],
            q: [0.0; AXES],
            state: BoardState::On,
            drives: [DriveState::On; AXES],
            fault: Some("中".repeat(100)), // 300 UTF-8 bytes -> must truncate on char boundary <= 200
            clearable: true,
            now: 1.0,
            off: 0.0,
            back_mask: Some(0b0010_1101),
        },
        fw: 0x1234_5678,
        cfg: 0xCAFE_BABE,
        tgt: 11,
        ack: 10,
        qok: QOK_ALL,
    };
    let wire = encode(&WireMsg::Status(st.clone())).unwrap();
    let decoded = decode(&wire[..wire.len() - 1]).unwrap();
    let WireMsg::Status(got) = decoded else {
        panic!("expected status");
    };
    assert_eq!(got.status.back_mask, Some(0b0010_1101));
    let fault = got.status.fault.as_deref().unwrap();
    assert!(fault.len() <= 200);
    assert_eq!(fault.len() % 3, 0);

    st.status.back_mask = None;
    st.status.fault = None;
    let wire2 = encode(&WireMsg::Status(st)).unwrap();
    let WireMsg::Status(got2) = decode(&wire2[..wire2.len() - 1]).unwrap() else {
        panic!("expected status");
    };
    assert_eq!(got2.status.back_mask, None);
}

#[test]
fn wire_config_rejects_invalid_q_ref_mask() {
    let cmd = ConfigCmd {
        seq: 1,
        addr: [1, 2, 3, 4, 5, 6],
        sign: [1; AXES],
        turns: [0; AXES],
        current: [CURRENT_DEFAULT; AXES],
        q_ref: Some([Some(0.0); AXES]),
    };
    let raw = encode(&WireMsg::Config(cmd)).unwrap();
    let mut body = cobs_decode(&raw[..raw.len() - 1]).unwrap();
    // Corrupt q_ref mask byte (immediately before the 6*4 = 24 bytes of f32 refs and 2-byte CRC).
    let mask_idx = body.len() - 27;
    body[mask_idx] = 0x7F;
    let crc = crc16(&body[..body.len() - 2]).to_le_bytes();
    let n = body.len();
    body[n - 2] = crc[0];
    body[n - 1] = crc[1];
    let bad_cobs = cobs_encode(&body);
    assert!(decode(&bad_cobs).is_err());
}

#[test]
fn wire_health_all_ten_additive_tail_lengths_roundtrip() {
    let mut h = HealthMsg {
        seq: 1,
        f5_deferred: 1,
        f5_clipped: 2,
        stray: 3,
        bad_crc: 4,
        tx_refused: 5,
        tec: [1, 2],
        rec: [3, 4],
        asks: [10; AXES],
        misses: [1; AXES],
        skips: [0; AXES],
        slips: [0; AXES],
        giveups: [0; AXES],
        reset: None,
        up_ms: None,
        turns: None,
        turns_crc: None,
        aux: None,
        fan: None,
        mpwr: None,
        ambiguous: None,
        down: None,
        quiet: None,
        tgt: None,
    };

    let check = |msg: &HealthMsg| {
        let raw = encode(&WireMsg::Health(Box::new(msg.clone()))).unwrap();
        let WireMsg::Health(got) = decode(&raw[..raw.len() - 1]).unwrap() else {
            panic!("expected health");
        };
        assert_eq!(*got, *msg);
    };

    check(&h); // 1: base
    h.reset = Some(2);
    h.up_ms = Some(12345);
    check(&h); // 2: +reset/up_ms
    h.turns = Some([1, -2, 3, -4, 5, -6]);
    h.turns_crc = Some(0xDEAD_BEEF);
    check(&h); // 3: +turns
    h.aux = Some([1, 2, 3, 4, 5, 6, 7]);
    check(&h); // 4: +aux
    h.fan = Some(FanState {
        seq: 0,
        level: 500,
        pm: 400,
        duty: 450,
        kick: false,
    });
    check(&h); // 5: +fan
    h.mpwr = Some(MpwrState {
        seq: 0,
        on: true,
        ms: 900,
        dwell_ms: 200,
    });
    check(&h); // 6: +mpwr
    h.ambiguous = Some([Some(1), None, Some(-2), None, Some(0), None]);
    check(&h); // 7: +ambiguous
    h.down = Some([0, 1, 2, 3]);
    check(&h); // 8: +down
    h.quiet = Some((100, 1, 50));
    check(&h); // 9: +quiet
    h.tgt = Some([21, 22, 23]);
    check(&h); // 10: +TARGET counters
}

#[test]
fn fan_level_refusal_names_the_level_like_the_python_wire() {
    // host/link/wirefan.py encode_cmd / decode_cmd word these; the daemon's text
    // reaches the operator (tests/test_fan.py pins "fan level 1001" on both runners).
    let e = encode(&WireMsg::Fan(FanCmd {
        seq: 1,
        level: 1001,
    }))
    .unwrap_err();
    assert_eq!(
        e.to_string(),
        "fan level 1001: 0-1000, or 65535 to only ask"
    );
    let mut p = 1u16.to_le_bytes().to_vec();
    p.extend_from_slice(&1001u16.to_le_bytes());
    let raw = frame(T_FAN, &p).unwrap();
    let e = decode(&raw[..raw.len() - 1]).unwrap_err();
    assert_eq!(e.to_string(), "fan level 1001");
    assert!(
        encode(&WireMsg::Fan(FanCmd {
            seq: 1,
            level: FAN_QUERY
        }))
        .is_ok()
    );
}
