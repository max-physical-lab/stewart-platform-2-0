//! SC10 (#1120): incident #1109 replayed through rtcore's turn judge from the bytes felix recorded
//! (`tests/fixtures/reader_lag_1109.raw.0.gz`, the fixture of `tests/test_reader_lag.py`). The hub's reader, starved of
//! CPU, lost most of the G474's STATUS; the host's guard stopped the machine on a half-turn step of legs 0, 3 and 4 that
//! was the planned move seen across 78 lost frames. The frames are decoded by the link's decoder and judged as the loop
//! judges each one it drains (`ControlEngine::judge_arrival`: seq, board On, qok, reads, stamps).
//!
//! The judge, not the loop, is replayed: the loop's own commands are not in the recording (the planned move is), so a
//! loop fed these reads trips its command guard on its hold first. The judge's trip under drive is pinned in
//! `sp2-core/tests/turn_relabel_trip.rs`.
#![allow(clippy::unwrap_used, clippy::expect_used)]

use std::io::Read;
use std::path::PathBuf;

use sp2_core::LEGS;
use sp2_core::safety::turnjump::{Relabel, TURN_RAD, TurnJudge};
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
    // A record: link time f64, direction u8, length u32, then the bytes (`host/base/eventlog.py` HEAD).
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

/// The judge fed the frames: each frame's recorded seq and its verdict. `renumber`: the frames are given consecutive
/// sequence numbers, so none reads as lost.
fn judge(frames: &[StatusMsg], renumber: bool) -> Vec<(u16, Option<Relabel>)> {
    let mut j = TurnJudge::new();
    frames
        .iter()
        .enumerate()
        .map(|(k, m)| {
            let seq = if renumber { k as u16 } else { m.seq };
            let on = m.status.state == BoardState::On;
            (m.seq, j.frame(seq, on, m.qok, &m.status.q, &m.status.t))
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
    let stepped = (0..LEGS).fold(0u8, |m, i| {
        m | (u8::from((at.status.q[i] - before.status.q[i]).abs() >= TURN_RAD / 2.0) << i)
    });
    assert_eq!(stepped, STEP_LEGS);
    assert_eq!(at.status.state, BoardState::On);
    assert!(
        at.seq.wrapping_sub(before.seq) > 1,
        "STATUS were lost before it"
    );
}

/// The host's guard stopped the machine on this step; rtcore judges it motion across the lost STATUS (the crank could
/// make it in the stamps' span) and relabels nothing over the whole recording.
#[test]
fn rtcore_judges_the_1109_step_across_lost_status_as_motion_and_relabels_nothing() {
    let relabels: Vec<_> = judge(&recorded(), false)
        .into_iter()
        .filter(|(_, r)| r.is_some())
        .collect();
    assert!(relabels.is_empty(), "{relabels:?}");
}

/// The control flipped (#1985): the same reads with no STATUS lost are judged by their stamps either way. The
/// stepped legs' own stamps stand 0.090-0.102 s apart (legs 4, 0, 3), past the board's stall gap, and the span is
/// one the crank could make the half turn in, so nothing is a relabel.
#[test]
fn the_same_reads_with_no_status_lost_are_still_motion_by_their_stamps() {
    let relabels: Vec<_> = judge(&recorded(), true)
        .into_iter()
        .filter(|(_, r)| r.is_some())
        .collect();
    assert!(relabels.is_empty(), "{relabels:?}");
}
