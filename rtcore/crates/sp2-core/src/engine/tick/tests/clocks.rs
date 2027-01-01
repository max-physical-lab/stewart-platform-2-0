use super::super::*;
use super::common::*;

/// #1727: the gyro alarm fits the ESP's clock by the link clock's own rise and rebase, which sp2-daemon's status_clock test compares with
/// the header: a typed copy fails here once the header changes.
#[test]
fn the_gyro_alarms_clock_takes_the_link_clocks_rise_and_rebase() {
    let engine = ControlEngine::new(symmetric_ik(), None, 800.0, 1);
    assert_eq!(
        [engine.machine.gyro.esp.rise, engine.machine.gyro.esp.rebase],
        [engine.clock.rise, engine.clock.rebase]
    );
}
