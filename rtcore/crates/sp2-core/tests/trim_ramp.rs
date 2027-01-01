//! What the trim's ramp adds to what the board reads: the budget keeps back `A_TRIM` for it (`tag_grid.rs` `A_G`), read at up to twice that where the
//! spacing grows, and no more, wherever its target goes (#1954).
#![cfg(machine = "stewart")]
#![allow(clippy::unwrap_used)]

use sp2_core::AXES;
use sp2_core::engine::{EngineCmd, TrimState};
use sp2_core::safety::accel::A_TRIM;
use sp2_core::safety::{SWITCH_MAX, SourceLabel, SourceSwitch, ramp};
use sp2_core::tag_grid::{A_G, filter_spacing_window};
use sp2_core::wire::BoardState;

mod common;
use common::cone_bench::{Bench, STREAM_HZ, Tape};
use common::draws;

/// At any spacing and wherever the target jumps, most often to just ahead of a trim at full speed, the ramp's speed changes by no more than its acceleration
/// gives, and it comes to rest on the target.
#[test]
fn the_ramp_keeps_to_its_acceleration_wherever_its_target_jumps() {
    let (least, longest) = filter_spacing_window(800.0);
    let mut draw = draws(1);
    let (mut trim, mut speed, mut want) = ([0.0; AXES], [0.0; AXES], [0.0; AXES]);
    for k in 0..200_000 {
        if draw() < 0.02 {
            want = std::array::from_fn(|i| {
                if draw() < 0.7 {
                    trim[i] + speed[i] * least * 4.0 * draw()
                } else {
                    0.03 * (2.0 * draw() - 1.0)
                }
            });
        }
        let dt = least * (longest / least).powf(draw());
        let (to, v) = ramp(Some(trim), Some(want), dt, Some(speed));
        let (to, v) = (to.unwrap(), v.unwrap());
        for i in 0..AXES {
            let went = (to[i] - trim[i]) / dt;
            assert!(
                (went - v[i]).abs() < 1e-9,
                "step {k}: went at {went}, said {}",
                v[i]
            );
            let read = ((went - speed[i]) / dt).to_degrees().abs();
            assert!(read <= A_TRIM * (1.0 + 1e-6), "step {k}: {read} deg/s^2");
        }
        (trim, speed) = (to, v);
    }
    for _ in 0..4000 {
        let dt = least * (longest / least).powf(draw());
        let (to, v) = ramp(Some(trim), Some(want), dt, Some(speed));
        (trim, speed) = (to.unwrap(), v.unwrap());
    }
    assert_eq!((trim, speed), (want, [0.0; AXES]), "at rest on its target");
}

/// From rest to a target that stays, the ramp never passes it, whatever the distance and the spacing.
#[test]
fn the_ramp_does_not_pass_a_target_that_stays() {
    let (least, longest) = filter_spacing_window(800.0);
    for dt in [least, 1.0 / 800.0, 0.007, longest] {
        for far in 1..=300 {
            let want = 1.7e-7 * f64::from(far).powi(2);
            let (mut trim, mut speed) = (None, None);
            let mut ticks = 0;
            while trim != Some([want; AXES]) || speed != Some([0.0; AXES]) {
                (trim, speed) = ramp(trim, Some([want; AXES]), dt, speed);
                let at = trim.unwrap()[0];
                assert!(at <= want, "{at} of {want} rad at {dt} s");
                ticks += 1;
                assert!(ticks < 4000, "{want} rad at {dt} s: not there");
            }
        }
    }
}

/// Reads what `add` puts on a crank (rad; `from` before the first tick) as the board does, at spacings drawn from all it can show: no more than `A_TRIM`.
fn keeps_to_its_share(what: &str, from: f64, mut add: impl FnMut(f64) -> f64) {
    let (least, longest) = filter_spacing_window(800.0);
    let mut draw = draws(3);
    let (mut t, mut at, mut speed) = (0.0, from, 0.0);
    while t < 2.0 {
        let dt = least * (longest / least).powf(draw());
        t += dt;
        let to = add(t);
        let went = (to - at) / dt;
        let read = ((went - speed) / dt).to_degrees().abs();
        assert!(
            read <= A_TRIM * (1.0 + 1e-6),
            "{what} at {t}: {read} deg/s^2"
        );
        (at, speed) = (to, went);
    }
}

/// A trim that starts for a new zero at 0 s, and a switch between two sources there and to a third at `again`: where each puts a crank (rad) at a time (s).
fn on_their_ramps(again: f64) -> (impl FnMut(f64) -> f64, impl FnMut(f64) -> f64) {
    let still = [0.0; AXES];
    let mut trim = TrimState::new(800.0);
    trim.cal = Some(still);
    trim.update(0.0, false, false, None);
    trim.cal = Some([0.02; AXES]);
    let source = |is_mode| SourceLabel {
        is_mode,
        pose_known: true,
    };
    let mut switch = SourceSwitch::new(800.0);
    switch.step([SWITCH_MAX; AXES], source(false), true, 0.0);
    let trimmed = move |t| {
        trim.update(t, true, false, None);
        trim.cur.unwrap()[0]
    };
    (trimmed, move |t| {
        let third = t >= again;
        let at = if third { SWITCH_MAX / 3.0 } else { 0.0 };
        switch.step([at; AXES], source(!third), true, t)[0]
    })
}

/// The trim and the switch between two sources go on their ramps by the time that passed, up to the longest tick. (Moved by less than a long tick, they lose
/// speed on it that the board reads.) A source that changes again while the switch is on its ramp takes no speed from it (#2010).
#[test]
fn the_trim_and_the_switch_go_on_by_the_time_that_passed() {
    keeps_to_its_share("trim", 0.0, on_their_ramps(f64::INFINITY).0);
    for again in 1..=200 {
        let again = f64::from(again) / 800.0;
        let what = format!("switch, again at {again} s,");
        keeps_to_its_share(&what, SWITCH_MAX, on_their_ramps(again).1);
    }
}

/// A gap longer than the longest tick moves them as far as that tick: the filter under them goes no further either.
#[test]
fn a_gap_moves_the_trim_and_the_switch_as_the_longest_tick_does() {
    let longest = filter_spacing_window(800.0).1;
    let after = |gap: f64| {
        let (mut trim, mut switch) = on_their_ramps(f64::INFINITY);
        let mut at = |t| (trim(t), switch(t));
        for k in 1..=40 {
            at(f64::from(k) / 800.0);
        }
        at(40.0 / 800.0 + gap * longest)
    };
    assert_eq!(after(4.0), after(1.5));
}

/// A balance takes its whole crank budget while the trim ramps to one zero after another (`SetCalZero`), most of them just ahead of it: the board reads the
/// two within what the budget keeps back for the trim, at every spacing.
#[test]
fn a_trim_that_moves_under_a_balance_stays_in_its_share() {
    let tape = Tape::load();
    let (least, longest) = filter_spacing_window(800.0);
    for seed in 0..100 {
        let mut draw = draws(seed);
        let mut b = Bench::at(tape.ik, &tape.tilted(0.0, 0.0));
        b.say(Some(tape.region()));
        let (t0, mut sent, mut jump, mut zero) = (b.t, -1.0, 0.0, 0.0);
        let mut target = tape.tilted(0.0, 0.0);
        while b.t - t0 < 3.0 {
            let t = b.t - t0;
            if t >= jump {
                jump = t + 0.02 + 0.28 * draw();
                target = tape.leaned(tape.cap_deg * draw().sqrt(), draw());
            }
            if t >= zero {
                zero = t + 0.02 + 0.28 * draw();
                let ahead = draw() < 0.7;
                let (at, speed) = (b.eng.trim.cur, b.eng.trim.vel);
                let cal = std::array::from_fn(|i| match (at, speed) {
                    (Some(at), Some(speed)) if ahead => at[i] + speed[i] * least * 4.0 * draw(),
                    _ => 0.03 * (2.0 * draw() - 1.0),
                });
                assert!(b.eng.apply_cmd(EngineCmd::SetCalZero(Some(cal))));
            }
            if (t * STREAM_HZ).floor() > sent {
                sent = (t * STREAM_HZ).floor();
                b.send(target);
            }
            b.tick_after(least * (longest / least).powf(draw()), BoardState::On);
        }
        let most = A_G + 2.0 * A_TRIM;
        assert!(
            b.peak <= most,
            "seed {seed}: {:.0} of {most:.0} deg/s^2",
            b.peak
        );
    }
}
