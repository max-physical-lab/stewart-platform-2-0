//! `EngineCmd::FreezeTrim` (#1678): a Stop the daemon did not itself see (a script stop, held in
//! the host) freezes the daemon's trim without braking or re-aiming anything, and no other
//! command but an accepted motion thaws it.
#![cfg(machine = "stewart")]
#![allow(clippy::unwrap_used, clippy::expect_used)]

mod common;

use common::symmetric_ik;
use sp2_core::AXES;
use sp2_core::engine::trim::TrimState;
use sp2_core::engine::{ControlEngine, EngineCmd};

fn engine() -> ControlEngine {
    ControlEngine::new(symmetric_ik(), None, 800.0, 4096)
}

#[test]
fn freeze_trim_freezes_the_trim_and_answers_true() {
    let mut eng = engine();
    assert!(!eng.is_trim_frozen());
    assert!(
        eng.apply_cmd(EngineCmd::FreezeTrim),
        "FreezeTrim must always apply"
    );
    assert!(eng.is_trim_frozen());
    assert!(
        eng.apply_cmd(EngineCmd::FreezeTrim),
        "a second FreezeTrim must still apply"
    );
    assert!(eng.is_trim_frozen());
}

/// One `frozen` flag, two setters (#1843 interaction): `TrimState::apply` drops the trim
/// only unfrozen, so a Stop's `FreezeTrim` standing first suppresses a trim drop (and its
/// reseat) entirely; unfrozen, the same cal target drops, and the drop freezes the trim at none
/// with the zeros kept. The trim-drop freeze (`freeze_trim_at`, rawward q restored) therefore
/// never stacks on a Stop freeze, and a Stop freeze over it changes nothing: the dropped `cur`
/// already stands.
#[test]
fn a_stop_freeze_suppresses_a_trim_drop() {
    let ik = symmetric_ik();
    let mut trim = TrimState::new(800.0);
    trim.cal = Some([10.0; AXES]); // FK(sent + target) cannot close at this target
    trim.update(0.0, false, false, None);
    assert!(trim.cur.is_some(), "premise: the trim is live");
    trim.freeze();
    let (sent, dropped_now) = trim.apply(&ik, [10.0; AXES], &[0.0; AXES], true, false);
    assert!(!dropped_now, "a frozen trim dropped");
    assert_eq!(sent, [0.0; AXES], "the frozen trim's cur changed");
    assert!(
        trim.cur.is_some() && trim.cal.is_some() && trim.dropped == 0,
        "the unsolvable target disturbed a frozen trim: cur={:?} cal={:?} dropped={}",
        trim.cur,
        trim.cal,
        trim.dropped
    );
    let mut unfrozen = TrimState::new(800.0);
    unfrozen.cal = Some([10.0; AXES]);
    unfrozen.update(0.0, false, false, None);
    unfrozen.vel = Some([0.01; AXES]); // (on its way: the next ramp starts from rest)
    let (_, dropped_now) = unfrozen.apply(&ik, [10.0; AXES], &[0.0; AXES], true, false);
    assert!(dropped_now, "premise: this cal target must drop unfrozen");
    assert!(
        unfrozen.frozen
            && (unfrozen.cur, unfrozen.vel) == (None, None)
            && unfrozen.cal == Some([10.0; AXES]),
        "the drop left {unfrozen:?}"
    );
}

#[test]
fn a_hold_does_not_thaw_a_frozen_trim() {
    let mut eng = engine();
    assert!(eng.apply_cmd(EngineCmd::FreezeTrim));
    assert!(eng.apply_cmd(EngineCmd::Hold));
    assert!(eng.is_trim_frozen(), "a hold thawed the trim a Stop froze");
}
