//! The telemetry payload both codecs are held to (#1331): tests/fixtures/ipc_telemetry.json is the frame this daemon writes for the
//! snapshot it names, and host/rtclient/protocol.py decodes the same bytes (tests/test_rtclient_telemetry_golden.py). The board's clock (each
//! drive's read time, its now and off, #1327) comes before each leg's relabel count (#1507), then the link's counters and the pose filter's
//! crank-check counts (#1325), the moving-gyro alarm (#1617), the followed command's age (#1876), the board's firmware id (#1860) and the
//! trim drops with whether it drives without its trim (#1995), the last fields: a layout change on either side fails one of the two.

#![allow(clippy::expect_used)]

use sp2_core::engine::{MachineState, ModeKind};
use sp2_daemon::link_stats::LinkCounts;
use sp2_daemon::protocol::{PROTOCOL, TELEMETRY_BYTES, TelemetrySnapshot};

const GOLDEN: &str = include_str!("../../../../tests/fixtures/ipc_telemetry.json");

fn golden() -> (Vec<u8>, serde_json::Value) {
    let doc: serde_json::Value = serde_json::from_str(GOLDEN).expect("the golden parses");
    let hex = doc["hex"].as_str().expect("a hex payload");
    let bytes = (0..hex.len())
        .step_by(2)
        .map(|i| u8::from_str_radix(&hex[i..i + 2], 16).expect("hex"))
        .collect();
    (bytes, doc["fields"].clone())
}

fn f64s(v: &serde_json::Value) -> [f64; 6] {
    core::array::from_fn(|i| v[i].as_f64().expect("a number"))
}

fn snapshot(f: &serde_json::Value) -> TelemetrySnapshot {
    assert_eq!(
        (f["state"].as_u64(), f["mode_kind"].as_u64()),
        (Some(5), Some(0)),
        "the golden is an On machine in Hold"
    );
    let n = |k: &str| f[k].as_u64().expect("an integer");
    TelemetrySnapshot {
        t_s: f["t_s"].as_f64().expect("t_s"),
        state: MachineState::On,
        board_state: n("board_state") as u8,
        mode_kind: ModeKind::Hold,
        qok: n("qok") as u8,
        flags: n("flags") as u8,
        drives_packed: n("drives_packed") as u16,
        back_byte: n("back_byte") as u8,
        pose: f64s(&f["pose"]),
        q_cmd: f64s(&f["q_cmd"]),
        q_read: f64s(&f["q_read"]),
        theta_s: f["theta_s"].as_f64().expect("theta_s"),
        jitter_p50_ms: f["jitter"][0].as_f64().expect("p50") as f32,
        jitter_p99_ms: f["jitter"][1].as_f64().expect("p99") as f32,
        jitter_max_ms: f["jitter"][2].as_f64().expect("max") as f32,
        ticks: n("ticks"),
        overruns: n("overruns"),
        trips: n("trips"),
        cfg: n("cfg") as u32,
        t_read: f64s(&f["t_read"]),
        board_now_s: f["board_now_s"].as_f64().expect("board_now_s"),
        board_off_s: f["board_off_s"].as_f64().expect("board_off_s"),
        link_s: f["link_s"].as_f64().expect("link_s"),
        spacing_violations: n("spacing_violations"),
        relabels: core::array::from_fn(|i| f["relabels"][i].as_u64().expect("a count") as u32),
        link: {
            let l = &f["link"];
            let c = |k: &str| l[k].as_u64().expect("a count");
            LinkCounts {
                sent: c("sent"),
                dropped: c("dropped"),
                status: c("status"),
                missed: c("missed"),
                bad: c("bad"),
                losses: c("losses"),
                reconnects: c("reconnects"),
                enables_acked: c("enables_acked"),
                max_gap_s: l["max_gap_s"].as_f64().expect("max_gap_s"),
            }
        },
        crank_shortfalls: n("crank_shortfalls"),
        crank_unverified: n("crank_unverified"),
        crank_budget_out: n("crank_budget_out"),
        abandons: n("abandons"),
        resynced: n("resynced"),
        tube_exits: n("tube_exits"),
        stream_expiries: n("stream_expiries"),
        gyro_resid_deg: f["gyro_resid_deg"].as_f64().expect("gyro_resid_deg"),
        gyro_state: n("gyro_state"),
        aim_age_ms: f["aim_age_ms"].as_f64().expect("aim_age_ms"),
        fw: n("fw") as u32,
        trim_drops: n("trim_drops"),
        trim_without: n("trim_without"),
    }
}

#[test]
fn the_daemon_writes_the_golden_telemetry_and_reads_it_back_with_the_boards_config_crc() {
    let (bytes, fields) = golden();
    assert_eq!(bytes.len(), TELEMETRY_BYTES);
    assert_eq!(
        TELEMETRY_BYTES, 484,
        "204 bytes, the board's config CRC (u32), each drive's read time, the board's now and off and the tick's link time (9 f64, #1327), \
         the pose filter's spacing violations (u64, #1495), each leg's relabel count (6 u32, #1507), the link's counters (8 u64 and \
         max_gap f64), the crank-check counts (3 u64), the abandoned motions (u64, #1325), the re-aimed holds (u64, #1540), \
         the ticks outside the tube (u64, #1539), the expired streams (u64, #1876), the moving-gyro alarm's residual (f64) and state (u64, #1617), the followed command's age (f64), the board's firmware id (u32, #1860) and the trim drops with whether it drives without its trim (2 u64, #1995)"
    );
    let snap = snapshot(&fields);
    assert_eq!(snap.to_bytes().as_slice(), bytes.as_slice());
    let back = TelemetrySnapshot::from_bytes(&bytes).expect("the golden decodes");
    assert_eq!(back, snap);
    assert_eq!(back.cfg, 0x8A24_F36D);
    assert_eq!(
        (
            back.t_read,
            back.board_now_s,
            back.board_off_s,
            back.link_s,
            back.spacing_violations
        ),
        ([1.25, 1.375, 1.5, 1.25, 1.375, 1.5], 1.625, -0.125, 1.75, 3)
    );
    assert_eq!(back.relabels, [1, 0, 2, 0, 0, 3]);
    let l = back.link;
    assert_eq!(
        (
            l.sent,
            l.dropped,
            l.status,
            l.missed,
            l.bad,
            l.losses,
            l.reconnects,
            l.enables_acked,
            l.max_gap_s
        ),
        (1001, 7, 998, 2, 1, 1, 1, 2, 0.0625)
    );
    assert_eq!(
        (
            back.crank_shortfalls,
            back.crank_unverified,
            back.crank_budget_out,
            back.abandons,
            back.resynced,
            back.tube_exits,
            back.stream_expiries
        ),
        (4, 5, 6, 3, 2, 7, 8)
    );
    assert_eq!(
        (back.gyro_resid_deg, back.gyro_state, back.aim_age_ms),
        (0.25, 3, 62.5)
    );
    assert_eq!(back.fw, 0x9902_286B);
    assert_eq!((back.trim_drops, back.trim_without), (2, 1));
    let longer = [bytes.as_slice(), &[0; 4]].concat();
    assert_eq!(TelemetrySnapshot::from_bytes(&longer), None);
    assert_eq!(
        TelemetrySnapshot::from_bytes(&bytes[..TELEMETRY_BYTES - 4]),
        None,
        "sp2.rt/16's frame, without the firmware id"
    );
}

/// The golden names the protocol the daemon speaks: a layout change that forgets `PROTOCOL` (the ping reply the host refuses another by,
/// host/rtclient/machine.py open) fails here, and the host's test reads the same sentence.
#[test]
fn the_golden_names_the_protocol_the_daemon_speaks() {
    let doc: serde_json::Value = serde_json::from_str(GOLDEN).expect("the golden parses");
    let said = doc["_"].as_str().expect("a description");
    // the last version it names (the ones before are the layout's history)
    let last = said.rfind("sp2.rt/").map(|i| &said[i..]);
    let last = last.and_then(|s| s.split_whitespace().next());
    assert_eq!(last, Some(PROTOCOL), "{said:?}");
}
