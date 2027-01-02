//! SC10 (#1120): incident #1109 replayed through rtcore's turn judge from the bytes felix recorded
//! (`tests/fixtures/reader_lag_1109.raw.0.gz`, the fixture of `tests/test_reader_lag.py`). The hub's reader, starved of
//! CPU, lost most of the G474's STATUS; the host's guard stopped the machine on a half-turn step of legs 0, 3 and 4 that
//! was the planned move seen across 78 lost frames. The frames are decoded by the link's decoder and judged as the loop
//! judges each one it drains (`ControlEngine::judge_arrival`: seq, board On, qok, reads, stamps).
//!
//! The judge, not the loop, is replayed: the loop's own commands are not in the recording (the planned move is), so a
//! loop fed these reads trips its command guard on its hold first. The judge's trip under drive is pinned in
//! `sp2-core/tests/turn_relabel_trip.rs`.
#![cfg(machine = "stewart")]
#![allow(clippy::unwrap_used, clippy::expect_used)]

use std::io::Read;
use std::path::PathBuf;

use sp2_core::AXES;
use sp2_core::safety::turnjump::{Relabel, TurnJudge, turn_rad};

const TURN_RAD: f64 = turn_rad(0);
use sp2_core::wire::{BoardState, Decoder, StatusMsg, WireMsg};
use sp2_daemon::rawlog::{HEADER_LEN, UP};

/// The frame of #1109's `turn_jump` (link t 3636.886): legs 0, 3 and 4 stepped half a turn from the frame before.
const STEP_SEQ: u16 = 44804;
const STEP_LEGS: u8 = 0b01_1001;

/// Every STATUS the hub read, in order.
fn recorded() -> Vec<StatusMsg> {
    let path = PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .join("../../../tests/fixtures/reader_lag_1109.raw.0.gz");
    let mut raw = Vec::new();
    flate2::read::GzDecoder::new(std::fs::File::open(path).unwrap())
        .read_to_end(&mut raw)
        .unwrap();
    let (mut decoder, mut frames, mut at) = (Decoder::new(), Vec::new(), 0);
    // A record: link time f64, direction u8, length u32, then the bytes (`hwc/motor/eventlog.py` HEAD).
    while at + HEADER_LEN <= raw.len() {
        let direction = raw[at + 8];
        let n = u32::from_le_bytes(raw[at + 9..at + HEADER_LEN].try_into().unwrap()) as usize;
        at += HEADER_LEN;
        if direction == UP {
            for msg in decoder.feed(&raw[at..at + n]) {
                if let WireMsg::Status(m) = msg {
                    frames.push(m);
                }
            }
        }
        at += n;
    }
    frames
}

/// The judge fed the frames: each frame's recorded seq and its verdict, with no sent cranks noted.
fn judge(frames: &[StatusMsg]) -> Vec<(u16, Option<Relabel>)> {
    let mut j = TurnJudge::new();
    frames
        .iter()
        .map(|m| {
            let on = m.status.state == BoardState::On;
            (
                m.seq,
                j.frame(on, m.qok, &m.status.q, &m.status.t, &m.status.t),
            )
        })
        .collect()
}

#[test]
fn the_recording_holds_a_half_turn_step_with_the_drives_on_after_lost_status() {
    let frames = recorded();
    let k = frames
        .iter()
        .position(|m| m.seq == STEP_SEQ)
        .expect("the recording holds the step");
    let (before, at) = (&frames[k - 1], &frames[k]);
    let stepped = (0..AXES).fold(0u8, |m, i| {
        m | (u8::from((at.status.q[i] - before.status.q[i]).abs() >= TURN_RAD / 2.0) << i)
    });
    assert_eq!(stepped, STEP_LEGS);
    assert_eq!(at.status.state, BoardState::On);
    assert!(
        at.seq.wrapping_sub(before.seq) > 1,
        "STATUS were lost before it"
    );
}

/// The recording holds no downlink targets (one PowerCmd only; the hub recorded the uplink), so the command
/// over the step's span is not known here and the judge answers strict: at the step frame, on legs 0, 3 and 4,
/// driven. The test pins that answer on the real frames; with the sent cranks noted, the same step is the
/// planned move it was (#1109, judged in `tests/turn_relabel_trip.rs`'s matrix by construction).
#[test]
fn without_the_sent_command_the_1109_step_is_a_relabel_at_that_frame() {
    let verdicts = judge(&recorded());
    let r = verdicts
        .iter()
        .find(|(seq, _)| *seq == STEP_SEQ)
        .and_then(|(_, r)| *r)
        .expect("a relabel at the step frame");
    assert_eq!(r.legs, STEP_LEGS);
    assert!(r.driven);
}
