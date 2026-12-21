//! Byte-for-byte golden verification of `sp2_core::wire` against
//! `tests/fixtures/wire_frames.json` (shared by Python and G474 C firmware).
#![allow(clippy::unwrap_used, clippy::expect_used)]

use std::fs;
use std::path::PathBuf;

use serde_json::Value;
use sp2_core::LEGS;
use sp2_core::wire::*;

fn unhex(s: &str) -> Vec<u8> {
    assert_eq!(s.len() % 2, 0);
    (0..s.len())
        .step_by(2)
        .map(|i| u8::from_str_radix(&s[i..i + 2], 16).unwrap())
        .collect()
}

fn load_fixture() -> Value {
    let path =
        PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../../tests/fixtures/wire_frames.json");
    let text = fs::read_to_string(&path).expect("read wire_frames.json");
    serde_json::from_str(&text).expect("parse wire_frames.json")
}

fn arr6_u8(v: &Value) -> [u8; LEGS] {
    let a = v.as_array().unwrap();
    core::array::from_fn(|i| a[i].as_u64().unwrap() as u8)
}

fn arr6_i8(v: &Value) -> [i8; LEGS] {
    let a = v.as_array().unwrap();
    core::array::from_fn(|i| a[i].as_i64().unwrap() as i8)
}

fn arr6_i16(v: &Value) -> [i16; LEGS] {
    let a = v.as_array().unwrap();
    core::array::from_fn(|i| a[i].as_i64().unwrap() as i16)
}

fn arr6_u16(v: &Value) -> [u16; LEGS] {
    let a = v.as_array().unwrap();
    core::array::from_fn(|i| a[i].as_u64().unwrap() as u16)
}

fn arr6_u32(v: &Value) -> [u32; LEGS] {
    let a = v.as_array().unwrap();
    core::array::from_fn(|i| a[i].as_u64().unwrap() as u32)
}

fn arr6_f64_opt(v: &Value) -> [f64; LEGS] {
    let a = v.as_array().unwrap();
    core::array::from_fn(|i| a[i].as_f64().unwrap_or(f64::NAN))
}

fn us_opt(v: &Value) -> f64 {
    v.as_i64().map_or(f64::NAN, |us| us as f64 * 1e-6)
}

fn build_msg(f: &Value) -> WireMsg {
    match f["type"].as_str().unwrap() {
        "target" => WireMsg::Target(Target {
            tag_s: us_opt(&f["tag_us"]),
            q: arr6_f64_opt(&f["q"]),
        }),
        "power" => WireMsg::Power(PowerCmd {
            seq: f["seq"].as_u64().unwrap() as u16,
            action: PowerAction::parse(f["action"].as_str().unwrap()).unwrap(),
            leg: f.get("leg").and_then(Value::as_u64).map(|x| x as u8),
        }),
        "config" => {
            let q_ref = f.get("q_ref").map(|r| {
                let a = r.as_array().unwrap();
                core::array::from_fn(|i| a[i].as_f64().map(|x| x as f32))
            });
            let cmd = ConfigCmd {
                seq: f["seq"].as_u64().unwrap() as u16,
                addr: arr6_u8(&f["addr"]),
                sign: arr6_i8(&f["sign"]),
                turns: arr6_i16(&f["turns"]),
                current: arr6_u16(&f["current"]),
                q_ref,
            };
            assert_eq!(cmd.crc(), f["crc32"].as_u64().unwrap() as u32);
            WireMsg::Config(cmd)
        }
        "origin" => WireMsg::Origin(OriginCmd {
            seq: f["seq"].as_u64().unwrap() as u16,
            turns: arr6_i16(&f["turns"]),
        }),
        "reply" => WireMsg::Reply(Reply {
            seq: f["seq"].as_u64().unwrap() as u16,
            ok: f["ok"].as_bool().unwrap(),
            text: f["text"].as_str().unwrap().to_string(),
        }),
        "status" => {
            let t_arr = f["t_us"].as_array().unwrap();
            let d_arr = f["drives"].as_array().unwrap();
            WireMsg::Status(StatusMsg {
                seq: f["seq"].as_u64().unwrap() as u16,
                status: Status {
                    t: core::array::from_fn(|i| us_opt(&t_arr[i])),
                    q: arr6_f64_opt(&f["q"]),
                    state: BoardState::parse(f["state"].as_str().unwrap()).unwrap(),
                    drives: core::array::from_fn(|i| {
                        DriveState::parse(d_arr[i].as_str().unwrap()).unwrap()
                    }),
                    fault: f["fault"].as_str().map(str::to_string),
                    clearable: f["clearable"].as_bool().unwrap(),
                    now: us_opt(&f["now_us"]),
                    off: us_opt(&f["off_us"]),
                    back_mask: None,
                },
                fw: f["fw"].as_u64().unwrap() as u32,
                cfg: f["cfg"].as_u64().unwrap() as u32,
                tgt: f["tgt"].as_u64().unwrap() as u16,
                ack: f["ack"].as_u64().unwrap() as u16,
                qok: f["qok"].as_u64().unwrap() as u8,
            })
        }
        "health" => {
            let tec = f["tec"].as_array().unwrap();
            let rec = f["rec"].as_array().unwrap();
            let aux = f.get("aux").map(|a| {
                let arr = a.as_array().unwrap();
                core::array::from_fn(|i| arr[i].as_u64().unwrap() as u32)
            });
            let fan = f.get("fan").map(|x| FanState {
                seq: 0,
                level: x["level"].as_u64().unwrap() as u16,
                pm: x["pm"].as_u64().unwrap() as u16,
                duty: x["duty"].as_u64().unwrap() as u16,
                kick: x["kick"].as_bool().unwrap(),
            });
            let mpwr = f.get("mpwr").map(|x| MpwrState {
                seq: 0,
                on: x["on"].as_bool().unwrap(),
                ms: x["ms"].as_u64().unwrap() as u32,
                dwell_ms: x["dwell_ms"].as_u64().unwrap() as u16,
            });
            let ambiguous = f.get("ambiguous").map(|a| {
                let arr = a.as_array().unwrap();
                core::array::from_fn(|i| arr[i].as_i64().map(|v| v as i16))
            });
            let down = f.get("down").map(|a| {
                let arr = a.as_array().unwrap();
                core::array::from_fn(|i| arr[i].as_u64().unwrap() as u32)
            });
            let quiet = f.get("quiet").map(|a| {
                let arr = a.as_array().unwrap();
                (
                    arr[0].as_u64().unwrap() as u32,
                    arr[1].as_u64().unwrap() as u8,
                    arr[2].as_u64().unwrap() as u16,
                )
            });
            WireMsg::Health(Box::new(HealthMsg {
                seq: f["seq"].as_u64().unwrap() as u16,
                f5_deferred: f["f5_deferred"].as_u64().unwrap() as u32,
                f5_clipped: f["f5_clipped"].as_u64().unwrap() as u32,
                stray: f["stray"].as_u64().unwrap() as u32,
                bad_crc: f["bad_crc"].as_u64().unwrap() as u32,
                tx_refused: f["tx_refused"].as_u64().unwrap() as u32,
                tec: [
                    tec[0].as_u64().unwrap() as u8,
                    tec[1].as_u64().unwrap() as u8,
                ],
                rec: [
                    rec[0].as_u64().unwrap() as u8,
                    rec[1].as_u64().unwrap() as u8,
                ],
                asks: arr6_u32(&f["asks"]),
                misses: arr6_u32(&f["misses"]),
                skips: arr6_u32(&f["skips"]),
                slips: arr6_u32(&f["slips"]),
                giveups: arr6_u32(&f["giveups"]),
                reset: f.get("reset").and_then(Value::as_u64).map(|x| x as u8),
                up_ms: f.get("up_ms").and_then(Value::as_u64).map(|x| x as u32),
                turns: f.get("turns").map(arr6_i16),
                turns_crc: f.get("turns_crc").and_then(Value::as_u64).map(|x| x as u32),
                aux,
                fan,
                mpwr,
                ambiguous,
                down,
                quiet,
                tgt: f.get("tgt").map(|a| {
                    let arr = a.as_array().unwrap();
                    core::array::from_fn(|i| arr[i].as_u64().unwrap() as u32)
                }),
            }))
        }
        "aux" => WireMsg::Aux(AuxCmd {
            seq: f["seq"].as_u64().unwrap() as u16,
            text: f["text"].as_str().unwrap().to_string(),
        }),
        "auxline" => WireMsg::AuxLine(AuxLine {
            seq: f["seq"].as_u64().unwrap() as u16,
            text: f["text"].as_str().unwrap().to_string(),
        }),
        "fan" => WireMsg::Fan(FanCmd {
            seq: f["seq"].as_u64().unwrap() as u16,
            level: f["level"].as_u64().unwrap() as u16,
        }),
        "fanstate" => WireMsg::FanState(FanState {
            seq: f["seq"].as_u64().unwrap() as u16,
            level: f["level"].as_u64().unwrap() as u16,
            pm: f["pm"].as_u64().unwrap() as u16,
            duty: f["duty"].as_u64().unwrap() as u16,
            kick: f["kick"].as_bool().unwrap(),
        }),
        "mpwr" => WireMsg::Mpwr(MpwrCmd {
            seq: f["seq"].as_u64().unwrap() as u16,
            level: f["level"].as_u64().unwrap() as u8,
        }),
        "mpwrstate" => WireMsg::MpwrState(MpwrState {
            seq: f["seq"].as_u64().unwrap() as u16,
            on: f["on"].as_bool().unwrap(),
            ms: f["ms"].as_u64().unwrap() as u32,
            dwell_ms: f["dwell_ms"].as_u64().unwrap() as u16,
        }),
        "light" => WireMsg::Light(LightCmd {
            seq: f["seq"].as_u64().unwrap() as u16,
            level: f["level"].as_u64().unwrap() as u16,
        }),
        "motion" => WireMsg::Motion(MotionCmd {
            seq: f["seq"].as_u64().unwrap() as u16,
            epoch: f["epoch"].as_u64().unwrap() as u32,
        }),
        "lightstate" => WireMsg::LightState(LightState {
            seq: f["seq"].as_u64().unwrap() as u16,
            level: f["level"].as_u64().unwrap() as u16,
        }),
        other => unreachable!("unhandled golden type: {other}"),
    }
}

#[test]
fn golden_crc16_vectors() {
    let fixture = load_fixture();
    for item in fixture["crc16"].as_array().unwrap() {
        let data = unhex(item["data"].as_str().unwrap());
        let want = item["crc"].as_u64().unwrap() as u16;
        assert_eq!(crc16(&data), want);
    }
}

#[test]
fn golden_cobs_vectors() {
    let fixture = load_fixture();
    for item in fixture["cobs"].as_array().unwrap() {
        let name = item["name"].as_str().unwrap();
        let data = unhex(item["data"].as_str().unwrap());
        let want = unhex(item["encoded"].as_str().unwrap());
        assert_eq!(cobs_encode(&data), want, "encode {name}");
        assert_eq!(cobs_decode(&want).unwrap(), data, "decode {name}");
    }
}

#[test]
fn golden_frames_cover_every_wiremsg_variant_and_power_action() {
    let fixture = load_fixture();
    let frames = fixture["frames"].as_array().unwrap();
    let types: std::collections::HashSet<&str> = frames
        .iter()
        .map(|f| f["fields"]["type"].as_str().unwrap())
        .collect();
    for want in [
        "target",
        "power",
        "config",
        "origin",
        "aux",
        "fan",
        "light",
        "motion",
        "mpwr",
        "status",
        "reply",
        "health",
        "auxline",
        "fanstate",
        "lightstate",
        "mpwrstate",
    ] {
        assert!(
            types.contains(want),
            "no golden frame for WireMsg variant {want}"
        );
    }
    let actions: std::collections::HashSet<&str> = frames
        .iter()
        .filter(|f| f["fields"]["type"] == "power")
        .map(|f| f["fields"]["action"].as_str().unwrap())
        .collect();
    for want in ["enable", "release", "stop", "clear", "reboot", "inject"] {
        assert!(
            actions.contains(want),
            "no golden frame for power action {want}"
        );
    }
}

#[test]
fn golden_frames_byte_for_byte() {
    let fixture = load_fixture();
    let frames = fixture["frames"].as_array().unwrap();
    assert!(!frames.is_empty());
    let mut dec = Decoder::new();
    for item in frames {
        let name = item["name"].as_str().unwrap();
        let want = unhex(item["hex"].as_str().unwrap());
        let msg = build_msg(&item["fields"]);
        let got = encode(&msg).expect(name);
        assert_eq!(got, want, "encode mismatch for {name}");

        let body = &want[..want.len() - 1];
        let parsed = decode(body).expect(name);
        let reencoded = encode(&parsed).expect(name);
        assert_eq!(reencoded, want, "decode+reencode mismatch for {name}");

        let streamed = dec.feed(&want);
        assert_eq!(streamed.len(), 1, "decoder stream count for {name}");
    }
    assert_eq!(dec.bad, 0);
    assert_eq!(dec.frames as usize, frames.len());
}
