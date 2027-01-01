//! What ends the region a balance is certified for (`engine/tick/stream.rs`, #1888, #1903), and what does not.
#![cfg(machine = "stewart")]
#![allow(clippy::unwrap_used)]

use sp2_core::AXES;
use sp2_core::engine::modes::ControlMode;
use sp2_core::engine::{Abandon, EngineCmd};
use sp2_core::machine::stewart::TiltRegion;
use sp2_core::machine::stewart::tube::ball_dist;
use sp2_core::wire::BoardState;

mod common;
use common::cone_bench::{Bench, DT, SAME_POSE_MM, Tape, within_the_budget};

type End = (&'static str, fn(&mut Bench));

/// A region ends with the stream it was said for: after a hold, a Stop, a lost link, a host stall, a planned move, an emergency stop, a guard trip,
/// the drives off, and at the next stream's own word, a stream is followed as one no region was ever said for.
#[test]
fn a_region_does_not_outlive_its_stream() {
    let tape = Tape::load();
    let stream: Vec<_> = tape.stream("a").into_iter().filter(|s| s.0 < 3.0).collect();
    let level = stream[0].1;
    // what ends the balance before, and how many ticks pass until the next stream
    let ends: [End; 12] = [
        ("a hold", |b| assert!(b.eng.apply_cmd(EngineCmd::Hold))),
        ("a Stop", |b| assert!(b.eng.apply_cmd(EngineCmd::Stop))),
        // (what the daemon's intake asks of the engine: rt_loop.rs)
        ("a lost link", |b| {
            b.eng.invalidate_motion(Abandon::LinkInterrupted);
        }),
        ("a host stall", |b| {
            b.tick_after(0.3, BoardState::On);
        }),
        ("a planned move", |b| {
            let stay = [b.eng.setpoint; 8];
            assert!(b.eng.traj.load(1, DT, &stay, &[[0.0; AXES]; 8]));
            assert!(b.eng.apply_cmd(EngineCmd::StartTrajectory {
                id: 1,
                start_t: b.t
            }));
            for _ in 0..16 {
                b.tick(BoardState::On);
            }
            assert!(matches!(b.eng.mode, ControlMode::Hold { .. }));
        }),
        ("an emergency stop", |b| {
            b.tick_with(DT, BoardState::On, |i| i.emergency_stop = true);
            b.off_and_on();
        }),
        (
            "an emergency stop on the tick that reads the board off",
            |b| {
                b.tick_with(DT, BoardState::Off, |i| i.emergency_stop = true);
                b.off_and_on();
            },
        ),
        ("the drives off after a tick with no status", |b| {
            b.tick_with(DT, BoardState::On, |i| i.status = None);
            b.off_and_on();
        }),
        ("a guard trip", |b| {
            let out = b.tick_with(DT, BoardState::On, |i| i.t = f64::NAN);
            assert!(out.tripped.is_some());
            b.off_and_on();
        }),
        ("the drives off", Bench::off_and_on),
        ("a fault of the board", |b| {
            for _ in 0..160 {
                b.tick_with(DT, BoardState::Fault, |_| ());
            }
            for _ in 0..4 {
                b.tick_with(DT, BoardState::On, |_| ());
            }
            b.tick(BoardState::On);
        }),
        ("the next stream's word", |b| b.say(None)),
    ];
    for (what, end) in ends {
        let run = |region: Option<TiltRegion>| {
            let mut b = Bench::at(tape.ik, &level);
            b.say(region);
            for _ in 0..80 {
                b.send(level);
                b.tick(BoardState::On);
            }
            end(&mut b);
            b.play(&stream).0
        };
        let (with, without) = (run(Some(tape.region())), run(None));
        let apart = with
            .iter()
            .zip(&without)
            .map(|(a, b)| ball_dist(&a.1, &b.1));
        let apart = apart.fold(0.0, f64::max);
        assert!(apart < SAME_POSE_MM, "after {what}: {apart} mm apart");
    }
}

/// The host names the cone once, at the start of the balance, so what passes without ending it leaves the balance in its cone (#1903): its targets
/// paused for longer than any clock would allow, a read missing for a tick of a pause, a first target that comes late. It goes on as if the cone were named anew.
#[test]
fn a_balance_goes_on_in_its_cone_after_a_pause() {
    let tape = Tape::load();
    let (before, after): (Vec<_>, Vec<_>) = tape.stream("a").into_iter().partition(|s| s.0 < 3.0);
    let after: Vec<_> = after.into_iter().map(|(t, p)| (t - 3.0, p)).collect();
    let pauses: [End; 4] = [
        ("5 s without a target", |b| {
            for _ in 0..4000 {
                b.tick(BoardState::On);
            }
        }),
        ("a read missing for a tick of a pause", |b| {
            for _ in 0..800 {
                b.tick(BoardState::On);
            }
            b.tick_with(DT, BoardState::On, |i| {
                i.status.as_mut().unwrap().qok = 0;
            });
            b.tick(BoardState::On);
        }),
        ("a tick of a pause with no status", |b| {
            for _ in 0..800 {
                b.tick(BoardState::On);
            }
            b.tick_with(DT, BoardState::On, |i| i.status = None);
            b.tick(BoardState::On);
        }),
        ("a word 5 s ahead of its stream", |b| {
            assert!(b.eng.apply_cmd(EngineCmd::Hold));
            b.say(Some(Tape::load().region()));
            for _ in 0..4000 {
                b.tick(BoardState::On);
            }
        }),
    ];
    for (what, pause) in pauses {
        let run = |again: bool| {
            let mut b = Bench::at(tape.ik, &before[0].1);
            b.say(Some(tape.region()));
            b.play(&before);
            pause(&mut b);
            if again {
                b.say(Some(tape.region()));
            }
            let (path, out) = b.play(&after);
            assert_eq!((out.tube_exits, out.crank_shortfalls), (0, 0), "{what}");
            path
        };
        let (said_once, said_again) = (run(false), run(true));
        let apart = said_once
            .iter()
            .zip(&said_again)
            .map(|(a, b)| ball_dist(&a.1, &b.1))
            .fold(0.0, f64::max);
        assert!(apart < SAME_POSE_MM, "after {what}: {apart} mm apart");
    }
}

/// The next stream's word takes the region from under a balance in full motion: the filter goes on along the chain, with no jump, and off the way it
/// takes while the region stands. (The stream goes on twice as fast: at its own pace the filter keeps up along the chain too, on the same way.)
#[test]
fn a_region_ended_in_motion_leaves_the_chain() {
    let tape = Tape::load();
    let (before, after): (Vec<_>, Vec<_>) = tape.stream("a").into_iter().partition(|s| s.0 < 4.0);
    let after: Vec<_> = after
        .into_iter()
        .map(|(t, p)| ((t - 4.0) / 2.0, p))
        .collect();
    let run = |then: Option<TiltRegion>| {
        let mut b = Bench::at(tape.ik, &before[0].1);
        b.say(Some(tape.region()));
        b.play(&before);
        b.say(then);
        let (path, out) = b.play(&after);
        assert_eq!((out.tube_exits, out.crank_shortfalls), (0, 0));
        path
    };
    let (ended, stands) = (run(None), run(Some(tape.region())));
    let apart = ended
        .iter()
        .zip(&stands)
        .map(|(a, b)| ball_dist(&a.1, &b.1))
        .fold(0.0, f64::max);
    assert!(
        apart > 1.0,
        "still followed as a region: {apart} mm apart at most"
    );
}

/// A stream that starts while the last one still brakes takes the motion over as it is, whatever cone it names: the plate is not taken for one at rest
/// (the guard would read the speed it lost in one tick, and trip).
#[test]
fn a_stream_that_starts_during_the_brake_goes_on_from_its_speed() {
    let tape = Tape::load();
    let before: Vec<_> = tape.stream("a").into_iter().filter(|s| s.0 < 4.0).collect();
    for (what, next) in [("none", None), ("the same", Some(tape.region()))] {
        let mut b = Bench::at(tape.ik, &before[0].1);
        b.say(Some(tape.region()));
        b.play(&before);
        assert!(b.eng.apply_cmd(EngineCmd::Hold));
        b.tick(BoardState::On);
        assert!(
            matches!(b.eng.mode, ControlMode::PoseBrake),
            "premise: it brakes"
        );
        b.say(next);
        let on: Vec<_> = (0..120)
            .map(|k| (f64::from(k) * 0.0085, before[0].1))
            .collect();
        let (path, out) = b.play(&on);
        within_the_budget(what, &b, &out);
        let left = ball_dist(&path.last().unwrap().1, &before[0].1);
        assert!(left < 0.01, "{what}: {left} mm from its target at the end");
    }
}
