//! The gimbal's player: two axes on the wire, the identity kinematics with its travel, and a planned path, a live follow and stops that stay
//! inside each axis' own budget.
#![cfg(machine = "gimbal")]
#![allow(clippy::unwrap_used, clippy::expect_used)]

use sp2_core::AXES;
use sp2_core::engine::{
    ControlEngine, EngineCmd, ModeKind, StatusSnapshot, TickInput, TickOutput, spline_curvature,
};
use sp2_core::machine::{Kinematics, TRAVEL_DEG, brake_durations};
use sp2_core::safety::check_jump;
use sp2_core::safety::turnjump::v_max_rad_s;
use sp2_core::tag_grid::A_AXIS;
use sp2_core::wire::*;

const HZ: f64 = 800.0;
const DT: f64 = 1.0 / HZ;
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
const LO: [f64; AXES] = [-200.0, -45.0];
const HI: [f64; AXES] = [200.0, 90.0];

fn ik() -> Kinematics {
    Kinematics::new(LO, HI).unwrap()
}

/// The engine on a board that reads exactly what it was last sent.
struct Run {
    eng: ControlEngine,
    t: f64,
    ticks: u64,
    /// Tick spacings, taken in turn.
    spacing: &'static [f64],
    reads: [f64; AXES],
    sent: Vec<(f64, [f64; AXES])>,
}

impl Run {
    fn on() -> Self {
        Self::on_at(EVEN)
    }

    fn on_at(spacing: &'static [f64]) -> Self {
        let mut run = Self {
            t: 0.0,
            spacing,
            eng: ControlEngine::new(ik(), HZ, 8192),
            ticks: 0,
            reads: [0.0; AXES],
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
        self.t += self.spacing[self.ticks as usize % self.spacing.len()];
        self.ticks += 1;
        let t = self.t;
        let seq = self.ticks as u16;
        let drive = if board == BoardState::On {
            DriveState::On
        } else {
            DriveState::Off
        };
        let out = self.eng.step(TickInput {
            t,
            link_t: t,
            link_up: true,
            status: Some(StatusSnapshot {
                seq,
                board_state: board,
                drives: [drive; AXES],
                clearable: false,
                now_s: t,
                off_s: 0.0,
                t_s: [t; AXES],
                q_rad: self.reads,
                qok: QOK_ALL,
                tgt: seq,
                ack: 0,
                cfg: 1,
                fw: 1,
                back_mask: None,
            }),
            emergency_stop: false,
        });
        assert_eq!(out.tripped, None, "tick {}", self.ticks);
        if let Some(q) = out.send_q {
            self.reads = q;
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

    fn at_deg(&self) -> [f64; AXES] {
        self.reads.map(f64::to_degrees)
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

    /// A minimum-jerk path from where the command stands (zero) to `end` over `secs`.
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
fn travel_is_kept_and_an_axis_outside_it_may_only_come_back() {
    assert!(Kinematics::new([-TRAVEL_DEG[0] - 1.0, LO[1]], HI).is_err());
    assert!(Kinematics::new(LO, [HI[0], TRAVEL_DEG[1] + 1.0]).is_err());
    assert!(Kinematics::new([1.0, LO[1]], HI).is_err());
    let ik = ik();
    assert!(ik.reachable(&[200.0, -45.0]));
    assert!(!ik.reachable(&[200.1, 0.0]));
    assert!(!ik.reachable(&[0.0, -45.1]));
    let outside = [0.0, -60.0f64.to_radians()];
    assert!(ik.solve(&[0.0, -50.0], Some(&outside), None).is_ok());
    assert!(ik.solve(&[0.0, -61.0], Some(&outside), None).is_err());
    assert_eq!(Kinematics::gap(7.0), 7.0);
}

#[test]
fn a_planned_path_arrives_inside_each_axis_limits() {
    let mut run = Run::on();
    run.load(1, [90.0, 40.0], 3.0);
    for _ in 0..2800 {
        run.tick(BoardState::On);
    }
    run.assert_inside_limits();
    run.assert_rests_at([90.0, 40.0], 1e-6);
}

#[test]
fn a_live_follow_takes_a_new_target_midway_inside_each_axis_limits() {
    let mut run = Run::on();
    run.follow([180.0, 80.0], 480);
    assert!(run.at_deg()[0] > 10.0 && run.at_deg()[0] < 170.0, "midway");
    run.follow([-90.0, -30.0], 8000);
    run.assert_inside_limits();
    run.assert_rests_at([-90.0, -30.0], 0.05);
}

#[test]
fn a_target_past_the_travel_stops_at_its_edge_and_holds_back_no_other_axis() {
    let mut run = Run::on();
    run.follow([90.0, 120.0], 8000);
    run.assert_inside_limits();
    run.assert_rests_at([90.0, HI[1]], 0.05);
}

#[test]
fn a_stop_from_a_stream_at_speed_brakes_inside_each_axis_limits() {
    let mut run = Run::on_at(UNEVEN);
    run.follow([190.0, 85.0], 480);
    assert!(run.eng.apply_cmd(EngineCmd::Stop));
    let from = run.at_deg();
    let mut last = run.tick(BoardState::On);
    for _ in 0..4000 {
        last = run.tick(BoardState::On);
    }
    assert_eq!(last.mode_kind, ModeKind::Hold);
    assert!(run.at_deg()[0] > from[0], "it did not stop dead");
    run.assert_inside_limits();
}

#[test]
fn a_stop_from_a_planned_path_at_speed_brakes_each_axis_under_its_own_cap() {
    let mut run = Run::on_at(UNEVEN);
    run.load(1, [90.0, 90.0], 2.0);
    for _ in 0..800 {
        run.tick(BoardState::On);
    }
    assert!(run.eng.apply_cmd(EngineCmd::Stop));
    for _ in 0..4000 {
        run.tick(BoardState::On);
    }
    run.assert_inside_limits();
    let n = run.sent.len();
    assert_eq!(run.sent[n - 1].1, run.sent[n - 100].1, "at rest");
    assert!(run.at_deg()[0] < 90.0 && run.at_deg()[0] > 45.0);
}

/// Every state of a move that ends inside the travel at rest and never asks an axis for more than its budget: a Stop there ends inside too.
#[test]
fn a_stop_from_any_state_of_a_legal_move_ends_inside_the_travel() {
    let ik = ik();
    let (lo, hi) = ik.travel();
    let grid = 24;
    for i in 0..AXES {
        let a = A_AXIS[i];
        for edge in [lo[i], hi[i]] {
            for vk in 1..=grid {
                let v = v_max_rad_s(i).to_degrees() * f64::from(vk) / f64::from(grid);
                let shortest = v * v / (2.0 * a);
                for rk in 0..=grid {
                    let room = shortest
                        + (edge.abs() * 2.0 - shortest).max(0.0) * f64::from(rk) / f64::from(grid);
                    let mut v0 = [0.0; AXES];
                    let mut q0 = [0.0; AXES];
                    v0[i] = (v * edge.signum()).to_radians();
                    q0[i] = (edge - room * edge.signum()).to_radians();
                    let dur = brake_durations(&ik, &q0, &v0, 40.0);
                    let stop = v * dur[i] / 2.0;
                    assert!(
                        stop <= room + 1e-9,
                        "axis {i}: {v} deg/s, {room} deg left, stops over {stop}"
                    );
                }
            }
        }
    }
}

/// One frame may move each axis by two late periods of its own drive speed, and no more.
#[test]
fn the_jump_guard_is_each_axis_own() {
    let reads = [0.0; AXES];
    for i in 0..AXES {
        let late = v_max_rad_s(i) * 2.0 / HZ;
        for (gap, ok) in [(late, true), (late * 1.01, false)] {
            let mut q = reads;
            q[i] = gap;
            let jump = check_jump(&q, Some((&reads, 0.0)), &reads, DT, HZ);
            assert_eq!(jump.is_ok(), ok, "axis {i}: {jump:?}");
        }
    }
}
