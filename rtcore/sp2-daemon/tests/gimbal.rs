//! The gimbal's player: two endless axes, one turn each on the wire, and a planned path, a live follow and stops that keep each axis' own
//! budget at any tick spacing.
#![cfg(machine = "gimbal")]
#![allow(clippy::unwrap_used, clippy::expect_used)]

use rtcore::AXES;
use rtcore::engine::{
    ControlEngine, EngineCmd, ModeKind, StatusSnapshot, TickInput, TickOutput, spline_curvature,
};
use rtcore::machine::{Kinematics, SPEED_MAX, Unwrap, wire_rad};
use rtcore::safety::check_jump;
use rtcore::safety::turnjump::{TurnJudge, v_max_rad_s};
use rtcore::tag_grid::A_AXIS;
use rtcore::wire::*;

const HZ: f64 = 800.0;
const DT: f64 = 1.0 / HZ;

/// The engine on a board that holds exactly what it was last sent and reports it as the wire does (one turn, as f32), received as the daemon does.
struct Run {
    eng: ControlEngine,
    turned: Unwrap,
    t: f64,
    seq: u16,
    /// Tick spacings, taken in turn.
    spacing: &'static [f64],
    at: [f64; AXES],
    sent: Vec<(f64, [f64; AXES])>,
}

impl Run {
    fn on(spacing: &'static [f64]) -> Self {
        let mut run = Self {
            eng: ControlEngine::new(Kinematics, None, HZ, 8192),
            turned: Unwrap::default(),
            t: 0.0,
            seq: 0,
            spacing,
            at: [0.0; AXES],
            sent: Vec::new(),
        };
        for _ in 0..8 {
            run.tick(BoardState::Off);
        }
        for _ in 0..800 {
            run.tick(BoardState::On);
        }
        run.sent.clear();
        run
    }

    fn tick(&mut self, board: BoardState) -> TickOutput {
        self.t += self.spacing[usize::from(self.seq) % self.spacing.len()];
        self.seq = self.seq.wrapping_add(1);
        let (t, seq) = (self.t, self.seq);
        let drive = if board == BoardState::On {
            DriveState::On
        } else {
            DriveState::Off
        };
        let out = self.eng.step(TickInput {
            t,
            link_t: t,
            link_up: true,
            status: Some(self.turned.status(StatusSnapshot {
                seq,
                board_state: board,
                drives: [drive; AXES],
                clearable: false,
                now_s: t,
                off_s: 0.0,
                t_s: [t; AXES],
                q_rad: self.at.map(|q| f64::from(wire_rad(q) as f32)),
                qok: QOK_ALL,
                tgt: seq,
                ack: 0,
                cfg: 1,
                fw: 1,
                back_mask: None,
            })),
            emergency_stop: false,
        });
        assert_eq!(out.tripped, None, "tick {seq}");
        if let Some(q) = out.send_q {
            self.at = q;
            self.sent.push((t, q));
        }
        out
    }

    fn follow(&mut self, pose: [f64; AXES], ticks: usize) {
        for _ in 0..ticks {
            let expires_at = self.t + 0.2;
            assert!(
                self.eng
                    .apply_cmd(EngineCmd::SetPoseTarget { pose, expires_at })
            );
            self.tick(BoardState::On);
        }
    }

    fn stop_and_rest(&mut self) {
        assert!(self.eng.apply_cmd(EngineCmd::Stop));
        let mut out = self.tick(BoardState::On);
        for _ in 0..8000 {
            out = self.tick(BoardState::On);
        }
        assert!(
            matches!(out.mode_kind, ModeKind::Hold),
            "{:?}",
            out.mode_kind
        );
        assert_eq!(
            self.sent[self.sent.len() - 1].1,
            self.sent[self.sent.len() - 100].1
        );
    }

    fn at_deg(&self) -> [f64; AXES] {
        self.at.map(f64::to_degrees)
    }

    /// No target sent asks an axis for more than its budget or its drive speed, as the board reads them: the second divided difference over
    /// the targets' own times.
    fn assert_inside_limits(&self) {
        assert!(self.sent.len() > 2);
        for i in 0..AXES {
            let v: Vec<(f64, f64)> = self
                .sent
                .windows(2)
                .map(|w| {
                    let dt = w[1].0 - w[0].0;
                    ((w[1].1[i] - w[0].1[i]) / dt, dt)
                })
                .collect();
            let top = v.iter().fold(0.0f64, |m, v| m.max(v.0.abs()));
            assert!(top <= v_max_rad_s(i) * (1.0 + 1e-6), "axis {i}: {top}");
            let worst = v
                .windows(2)
                .fold(0.0f64, |m, w| {
                    m.max(((w[1].0 - w[0].0) / (0.5 * (w[0].1 + w[1].1))).abs())
                })
                .to_degrees();
            assert!(
                worst <= A_AXIS[i] * (1.0 + 1e-6),
                "axis {i}: {worst} of {}",
                A_AXIS[i]
            );
        }
    }

    fn assert_rests_at(&self, pose: [f64; AXES], tol_deg: f64) {
        let at = self.at_deg();
        for i in 0..AXES {
            assert!((at[i] - pose[i]).abs() < tol_deg, "{at:?} not {pose:?}");
        }
    }

    /// A minimum-jerk path from zero to `end` over `secs`.
    fn load(&mut self, id: u64, end: [f64; AXES], secs: f64) {
        let dt = 0.01;
        let n = (secs / dt).round() as usize;
        let poses: Vec<[f64; AXES]> = (0..=n)
            .map(|k| {
                let u = k as f64 / n as f64;
                let s = u * u * u * (10.0 + u * (-15.0 + 6.0 * u));
                end.map(|v| v * s)
            })
            .collect();
        assert!(
            self.eng
                .traj
                .load(id, dt, &poses, &spline_curvature(&poses))
        );
        let start_t = self.t;
        assert!(
            self.eng
                .apply_cmd(EngineCmd::StartTrajectory { id, start_t })
        );
    }
}

const EVEN: &[f64] = &[DT];
/// The loop's floor (half a period) beside two periods, the latest a tick may be at drive speed.
const UNEVEN: &[f64] = &[
    0.5 * DT,
    2.0 * DT,
    0.5 * DT,
    DT,
    2.0 * DT,
    2.0 * DT,
    0.5 * DT,
];

#[test]
fn the_wire_carries_two_axes() {
    let messages = [
        WireMsg::Target(Target {
            tag_s: 1.5,
            q: [0.5, -0.25],
        }),
        WireMsg::Status(StatusMsg {
            seq: 7,
            status: Status {
                t: [1.0, 2.0],
                q: [0.5, -0.25],
                state: BoardState::On,
                drives: [DriveState::On, DriveState::Off],
                fault: None,
                clearable: true,
                now: 3.0,
                off: 0.0,
                back_mask: Some(0b10),
            },
            fw: 4,
            cfg: 5,
            tgt: 6,
            ack: 6,
            qok: QOK_ALL,
        }),
    ];
    assert_eq!(QOK_ALL, 0b11);
    for msg in messages {
        let raw = encode(&msg).unwrap();
        let mut dec = Decoder::new();
        assert_eq!(dec.feed(&raw), vec![msg]);
    }
}

#[test]
fn a_target_on_the_wire_is_one_turn_of_the_angle() {
    let pi = std::f64::consts::PI;
    assert_eq!(wire_rad(pi), pi);
    assert_eq!(wire_rad(-pi), pi);
    let raw = encode(&WireMsg::Target(Target {
        tag_s: 1.5,
        q: [10.0, -4.0],
    }))
    .unwrap();
    let read = Decoder::new().feed(&raw);
    let want = [10.0 - 4.0 * pi, -4.0 + 2.0 * pi].map(|v| f64::from(v as f32));
    assert!(
        matches!(read.as_slice(), [WireMsg::Target(t)] if t.q == want),
        "{read:?}"
    );
}

#[test]
fn a_planned_path_turns_both_axes_several_times_and_arrives() {
    let mut run = Run::on(EVEN);
    run.load(1, [900.0, -1100.0], 6.0);
    for _ in 0..5600 {
        run.tick(BoardState::On);
    }
    run.assert_inside_limits();
    run.assert_rests_at([900.0, -1100.0], 1e-3);
}

#[test]
fn a_live_follow_takes_a_new_target_midway_across_turns() {
    let mut run = Run::on(UNEVEN);
    run.follow([800.0, 500.0], 400);
    assert!(run.at_deg()[0] > 10.0 && run.at_deg()[0] < 790.0, "midway");
    run.follow([-500.0, -400.0], 12000);
    run.assert_inside_limits();
    run.assert_rests_at([-500.0, -400.0], 0.05);
}

#[test]
fn a_stop_from_a_stream_at_speed_reads_within_the_budget_at_uneven_ticks() {
    let mut run = Run::on(UNEVEN);
    run.follow([1000.0, 800.0], 500);
    let from = run.at_deg();
    run.stop_and_rest();
    assert!(run.at_deg()[0] > from[0], "it did not stop dead");
    run.assert_inside_limits();
}

#[test]
fn a_stop_from_a_planned_path_at_speed_reads_within_the_budget_at_uneven_ticks() {
    let mut run = Run::on(UNEVEN);
    run.load(1, [900.0, 900.0], 4.0);
    for _ in 0..1400 {
        run.tick(BoardState::On);
    }
    let from = run.at_deg();
    run.stop_and_rest();
    assert!(
        run.at_deg()[0] > from[0] && run.at_deg()[0] < 900.0,
        "{from:?}"
    );
    run.assert_inside_limits();
}

/// Each axis' guard is its drive speed over the time passed: a late tick at that speed is no jump, a faster step is.
#[test]
fn the_jump_guard_is_each_axis_speed_over_the_time_passed() {
    let reads = [0.0; AXES];
    for i in 0..AXES {
        for periods in [1.0, 2.6] {
            let dt = periods / HZ;
            let top = SPEED_MAX[i].to_radians() * dt;
            for (gap, ok) in [(top, true), (top * 1.01, false)] {
                let mut q = reads;
                q[i] = gap;
                let jump = check_jump(&q, Some((&reads, 0.0)), &reads, dt, HZ);
                assert_eq!(jump.is_ok(), ok, "axis {i}, {periods} periods: {jump:?}");
            }
        }
    }
}

/// With the drives on, a read that comes so late that the axis may have gone half a turn says nothing about the count, though it reads as
/// no step at all. Drives that were off when the reads stopped have not driven it anywhere.
#[test]
fn a_gap_of_half_a_turn_at_full_speed_leaves_the_count_unknown() {
    for i in 0..AXES {
        let half_turn = std::f64::consts::PI / v_max_rad_s(i);
        for (on, gap, unknown) in [
            (true, 0.9 * half_turn, false),
            (true, 1.1 * half_turn, true),
            (false, 1.1 * half_turn, false),
        ] {
            let mut judge = TurnJudge::new();
            let q = [0.3; AXES];
            assert!(
                judge
                    .frame(on, QOK_ALL, &q, &[1.0; AXES], &[1.0; AXES])
                    .is_none()
            );
            let mut t = [1.0 + 0.01; AXES];
            t[i] = 1.0 + gap;
            assert_eq!(
                judge.frame(true, QOK_ALL, &q, &t, &t).map(|r| r.legs),
                unknown.then_some(1 << i),
                "axis {i}, drives on {on}"
            );
        }
    }
}
