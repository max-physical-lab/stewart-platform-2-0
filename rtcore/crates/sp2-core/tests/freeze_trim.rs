//! `EngineCmd::FreezeTrim` (#1678): a Stop the daemon did not itself see (a script stop, held in
//! the host) freezes the daemon's trim without braking or re-aiming anything, and no other
//! command but an accepted motion thaws it.
#![allow(clippy::unwrap_used, clippy::expect_used)]

mod common;

use common::symmetric_ik;
use sp2_core::engine::{ControlEngine, EngineCmd};

fn engine() -> ControlEngine {
    ControlEngine::new(symmetric_ik(), None, 800.0, 200e-6, 1.0, 4096)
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

#[test]
fn a_hold_does_not_thaw_a_frozen_trim() {
    let mut eng = engine();
    assert!(eng.apply_cmd(EngineCmd::FreezeTrim));
    assert!(eng.apply_cmd(EngineCmd::Hold));
    assert!(eng.is_trim_frozen(), "a hold thawed the trim a Stop froze");
}
