//! Thread 1 (`rt-tick`): dedicated 800 Hz hard-real-time control loop.
//!
//! Owns `ControlEngine` exclusively — zero mutexes, zero blocking I/O, and
//! zero heap allocations or deallocations in the tick hot path.

use std::sync::Arc;
use std::sync::atomic::{AtomicBool, Ordering};
use std::thread;
use std::time::Duration;

use rtrb::{Consumer, Producer};
use sp2_core::LEGS;
use sp2_core::engine::{
    ControlEngine, ControlMode, EngineCmd, MachineState, StatusSnapshot, TickInput,
};

use crate::link_clock::LinkTime;
use crate::os_rt::promote_rt_tick;
use crate::protocol::{
    RtCommand, RtEvent, TapeSample, TelemetrySnapshot, board_state_code, pack_drives,
};
use crate::serial_io::{RtToSerial, SerialToRt};

const JITTER_RING: usize = 512;
const TELEM_STRIDE: u64 = 16; // 800 Hz / 16 = 50 Hz telemetry frames

/// Staged trajectory sent from `ipc-bridge` to `rt-tick` before `StartTrajectory`.
/// Returned via `traj_recycle_tx` so `rt-tick` NEVER deallocates the `Vec`.
#[derive(Debug)]
pub struct StagedTrajectory {
    pub ipc_id: u64,
    pub traj_id: u64,
    pub dt: f64,
    pub poses: Vec<[f64; LEGS]>,
}

pub struct RtChannels {
    pub serial_rx: Consumer<SerialToRt>,
    pub serial_tx: Producer<RtToSerial>,
    pub cmd_rx: Consumer<RtCommand>,
    pub traj_rx: Consumer<StagedTrajectory>,
    pub traj_recycle_tx: Producer<StagedTrajectory>,
    pub telem_tx: Producer<TelemetrySnapshot>,
    pub tape_tx: Producer<TapeSample>,
    pub event_tx: Producer<RtEvent>,
}

struct JitterStats {
    ring: [f32; JITTER_RING],
    scratch: [f32; JITTER_RING],
    count: usize,
    overruns: u64,
}

impl JitterStats {
    fn new() -> Self {
        Self {
            ring: [0.0; JITTER_RING],
            scratch: [0.0; JITTER_RING],
            count: 0,
            overruns: 0,
        }
    }

    fn record(&mut self, late_ms: f32, overrun: bool) {
        self.ring[self.count % JITTER_RING] = late_ms;
        self.count += 1;
        if overrun {
            self.overruns += 1;
        }
    }

    fn summary(&mut self) -> (f32, f32, f32) {
        let n = self.count.min(JITTER_RING);
        if n == 0 {
            return (0.0, 0.0, 0.0);
        }
        self.scratch[..n].copy_from_slice(&self.ring[..n]);
        self.scratch[..n].sort_unstable_by(f32::total_cmp);
        let p50 = self.scratch[n / 2];
        let p99 = self.scratch[(n * 99) / 100];
        let max = self.scratch[n - 1];
        (p50, p99, max)
    }
}

fn cmd_reply_code(cmd: EngineCmd, ok: bool) -> &'static str {
    if !ok {
        return "command rejected by control engine";
    }
    match cmd {
        EngineCmd::Stop => "stop",
        EngineCmd::Hold => "hold",
        EngineCmd::StartTrajectory { .. } => "started",
        EngineCmd::SetPoseTarget { .. } => "pose",
        EngineCmd::SetCrankTarget { .. } => "crank",
        EngineCmd::SetCalZero(_) => "cal set",
        EngineCmd::ClearTrip => "cleared",
    }
}

/// Steps 1–3 of one tick: fold in the serial status (every STATUS frame judged, the freshest kept), stage uploaded
/// trajectories and apply the IPC commands.
/// A link loss or a host stall on this tick refuses the drive commands and trajectory loads drained with it.
fn intake(
    engine: &mut ControlEngine,
    ch: &mut RtChannels,
    link_up: &mut bool,
    latest_status: &mut Option<StatusSnapshot>,
    now: f64,
) {
    // 1. Drain serial status. Each STATUS frame is judged by the turn judge as it is drained (`judge_arrival`), so a
    // tick that drains several loses none of them; the freshest one is this tick's status.
    let mut interrupted = false;
    while let Ok(s) = ch.serial_rx.pop() {
        interrupted |= *link_up && !s.link_up;
        *link_up = s.link_up;
        if let Some(st) = s.status.filter(|_| *link_up) {
            engine.judge_arrival(&st);
            *latest_status = Some(st);
        }
        if !*link_up {
            *latest_status = None;
        }
    }
    if interrupted {
        engine.invalidate_motion();
    }
    // A host stall abandons motion before anything drained on this tick is applied (see `observe_clock`).
    let stalled = engine.observe_clock(now);
    let driving_allowed = *link_up && !interrupted && !stalled;

    // 2. Stage uploaded trajectory (refuse mid-trajectory; recycle Vec off-RT).
    while let Ok(st) = ch.traj_rx.pop() {
        let busy = matches!(engine.mode, ControlMode::Trajectory { .. });
        let samples = st.poses.len();
        let ok = driving_allowed && !busy && engine.traj.load(st.traj_id, st.dt, &st.poses);
        let _ = ch.event_tx.push(RtEvent::TrajReply {
            id: st.ipc_id,
            ok,
            samples,
            busy,
        });
        // Send StagedTrajectory back to ipc-bridge for deallocation off the RT thread.
        let _ = ch.traj_recycle_tx.push(st);
    }

    // 3. Apply non-blocking IPC engine commands and report real engine ACK.
    while let Ok(req) = ch.cmd_rx.pop() {
        let cmd = match req.cmd {
            EngineCmd::StartTrajectory { .. } => EngineCmd::StartTrajectory { start_t: now },
            other => other,
        };
        let drive = matches!(
            cmd,
            EngineCmd::StartTrajectory { .. }
                | EngineCmd::SetPoseTarget { .. }
                | EngineCmd::SetCrankTarget { .. }
        );
        let ok = (!drive || driving_allowed) && engine.apply_cmd(cmd);
        if let Some(id) = req.ipc_id {
            let _ = ch.event_tx.push(RtEvent::CmdReply {
                id,
                ok,
                code: cmd_reply_code(cmd, ok),
            });
        }
    }
}

pub fn run_rt_thread(
    mut engine: ControlEngine,
    link: LinkTime,
    shutdown: Arc<AtomicBool>,
    estop: Arc<AtomicBool>,
    power_stop_pending: Arc<AtomicBool>,
    mut ch: RtChannels,
) {
    if let Err(msg) = promote_rt_tick(engine.rate_hz) {
        eprintln!("sp2-daemon rt-tick: {msg} (continuing at default scheduler class)");
    }

    let period_s = 1.0 / engine.rate_hz;
    let mut next_t = link.wall_s() + period_s;
    let mut link_up = false;
    let mut latest_status: Option<StatusSnapshot> = None;
    let mut ticks: u64 = 0;
    let mut prev_state = MachineState::Disconnected;
    let mut prev_trips: u64 = 0;
    let mut jitter = JitterStats::new();

    while !shutdown.load(Ordering::Relaxed) {
        sleep_until(&link, next_t, &shutdown);
        if shutdown.load(Ordering::Relaxed) {
            break;
        }
        let now = link.wall_s();
        let late_s = (now - next_t).max(0.0);
        let behind = late_s >= period_s;
        jitter.record((late_s * 1e3) as f32, behind);
        next_t = if behind {
            now + period_s
        } else {
            next_t + period_s
        };

        // 1–3. Serial status, trajectory loads and IPC commands (see `intake`).
        intake(&mut engine, &mut ch, &mut link_up, &mut latest_status, now);

        // 4. Consume atomic emergency stop flag (set by IPC Stop or client EOF).
        let emergency = estop.swap(false, Ordering::AcqRel);

        // 5. Run one deterministic zero-alloc control step.
        let out = engine.step(TickInput {
            t: now,
            link_up,
            status: latest_status,
            emergency_stop: emergency,
        });
        ticks += 1;

        // 6. Emit serial output: power_stop uses an atomic latch so it can NEVER be dropped.
        if out.power_stop {
            power_stop_pending.store(true, Ordering::Release);
            let _ = ch.serial_tx.push(RtToSerial::PowerStop);
        } else if let Some(q) = out.send_q {
            let _ = ch.serial_tx.push(RtToSerial::Target { tag_s: now, q });
        }

        // 7. Emit Copy trip event (formatted off-RT in ipc-bridge).
        if out.trips > prev_trips {
            prev_trips = out.trips;
            if let Some(trip) = out.tripped {
                let _ = ch.event_tx.push(RtEvent::Trip(trip));
            }
        }

        // 8. Stream 800 Hz tape sample (drop if consumer lags — never block RT!).
        let q_wire = out.send_q.unwrap_or(out.q_cmd);
        let _ = ch.tape_tx.push(TapeSample {
            t_s: now,
            q_cmd: core::array::from_fn(|i| q_wire[i] as f32),
            q_read: core::array::from_fn(|i| out.q_read[i] as f32),
            status_seq: latest_status.map_or(0, |s| s.seq),
            board_state: board_state_code(latest_status.map(|s| s.board_state)),
            qok: latest_status.map_or(0, |s| s.qok),
        });

        // 9. Emit telemetry snapshot at 50 Hz or immediately on state transition.
        if ticks.is_multiple_of(TELEM_STRIDE) || out.state != prev_state {
            prev_state = out.state;
            let (p50, p99, max) = jitter.summary();
            let flags = u8::from(link_up)
                | (u8::from(out.unreachable) << 1)
                | (u8::from(out.lost_pose) << 2)
                | (u8::from(out.stream_expired) << 3)
                | (u8::from(engine.is_trim_frozen()) << 4)
                | (u8::from(out.tripped.is_some()) << 5)
                | (u8::from(latest_status.is_some_and(|s| s.clearable)) << 6);
            let drives_packed = latest_status.map_or(0x0555, |s| pack_drives(s.drives));
            let back_byte = latest_status
                .and_then(|s| s.back_mask)
                .map_or(0, |m| 0x80 | (m & 0x3F));
            let _ = ch.telem_tx.push(TelemetrySnapshot {
                t_s: now,
                state: out.state,
                board_state: board_state_code(latest_status.map(|s| s.board_state)),
                mode_kind: out.mode_kind,
                qok: latest_status.map_or(0, |s| s.qok),
                flags,
                drives_packed,
                back_byte,
                pose: out.pose,
                q_cmd: out.q_cmd,
                q_read: out.q_read,
                theta_s: engine.clock.theta,
                jitter_p50_ms: p50,
                jitter_p99_ms: p99,
                jitter_max_ms: max,
                ticks,
                overruns: jitter.overruns,
                trips: out.trips,
            });
        }
    }
}

fn sleep_until(link: &LinkTime, target_s: f64, shutdown: &AtomicBool) {
    loop {
        if shutdown.load(Ordering::Relaxed) {
            return;
        }
        let rem = target_s - link.wall_s();
        if rem <= 0.0 {
            return;
        }
        let slice = rem.min(0.05);
        thread::sleep(Duration::from_secs_f64(slice));
    }
}

#[cfg(test)]
mod tests {
    #![allow(clippy::unwrap_used, clippy::expect_used)]

    use rtrb::RingBuffer;
    use sp2_core::kin::{CrankIK, LegGeom, ZERO_POSE};
    use sp2_core::safety::GuardTrip;
    use sp2_core::safety::turnjump::TURN_RAD;
    use sp2_core::wire::{BoardState, DriveState, QOK_ALL};

    use super::*;

    const DT: f64 = 1.0 / 800.0;

    /// The symmetric six-leg rig of `tests/host_stall_reseat.rs` (test-only copy).
    fn symmetric_ik() -> CrankIK {
        let center = [0.0, 0.0, 180.0];
        let (r_base, r_plate, crank) = (135.0, 110.0, 80.0);
        let mut legs = [LegGeom {
            upper: [0.0; 3],
            pivot: [0.0; 3],
            e1: [1.0, 0.0, 0.0],
            e2: [0.0, 0.0, 1.0],
            w: [0.0, 1.0, 0.0],
            c: crank,
            rod: 180.0,
        }; LEGS];
        for (i, slot) in legs.iter_mut().enumerate() {
            let pair = (i / 2) as f64;
            let sign = if i % 2 == 0 { 1.0 } else { -1.0 };
            let base_ang = pair * (std::f64::consts::TAU / 3.0) + sign * 0.25;
            let plate_ang = pair * (std::f64::consts::TAU / 3.0) + sign * 0.18;
            let pivot = [r_base * base_ang.cos(), r_base * base_ang.sin(), 0.0];
            let upper = [r_plate * plate_ang.cos(), r_plate * plate_ang.sin(), 180.0];
            let tang = [-base_ang.sin() * sign, base_ang.cos() * sign, 0.0];
            let lower = [
                pivot[0] + crank * tang[0],
                pivot[1] + crank * tang[1],
                pivot[2],
            ];
            let rod = ((upper[0] - lower[0]).powi(2)
                + (upper[1] - lower[1]).powi(2)
                + (upper[2] - lower[2]).powi(2))
            .sqrt();
            *slot = LegGeom {
                upper,
                pivot,
                e1: tang,
                e2: [0.0, 0.0, 1.0],
                w: [base_ang.cos(), base_ang.sin(), 0.0],
                c: crank,
                rod,
            };
        }
        CrankIK::new(center, legs)
    }

    fn status(seq: u16, board: BoardState, t: f64, q: [f64; LEGS]) -> StatusSnapshot {
        StatusSnapshot {
            seq,
            board_state: board,
            drives: [if board == BoardState::On {
                DriveState::On
            } else {
                DriveState::Off
            }; LEGS],
            clearable: false,
            now_s: t,
            off_s: 0.0,
            t_s: [t; LEGS],
            q_rad: q,
            qok: QOK_ALL,
            tgt: seq,
            ack: 0,
            cfg: 1,
            fw: 1,
            back_mask: None,
        }
    }

    /// The daemon's channels, with the test holding the near ends it feeds and the far ends it reads.
    struct Bench {
        engine: ControlEngine,
        ch: RtChannels,
        serial: Producer<SerialToRt>,
        cmds: Producer<RtCommand>,
        trajs: Producer<StagedTrajectory>,
        events: Consumer<RtEvent>,
        _far_ends: (
            Consumer<RtToSerial>,
            Consumer<StagedTrajectory>,
            Consumer<TelemetrySnapshot>,
            Consumer<TapeSample>,
        ),
        link_up: bool,
        latest: Option<StatusSnapshot>,
    }

    impl Bench {
        fn new(engine: ControlEngine) -> Self {
            let (serial, serial_rx) = RingBuffer::new(64);
            let (serial_tx, serial_out) = RingBuffer::new(64);
            let (cmds, cmd_rx) = RingBuffer::new(64);
            let (trajs, traj_rx) = RingBuffer::new(8);
            let (traj_recycle_tx, recycled) = RingBuffer::new(8);
            let (telem_tx, telem) = RingBuffer::new(64);
            let (tape_tx, tape) = RingBuffer::new(64);
            let (event_tx, events) = RingBuffer::new(64);
            Self {
                engine,
                ch: RtChannels {
                    serial_rx,
                    serial_tx,
                    cmd_rx,
                    traj_rx,
                    traj_recycle_tx,
                    telem_tx,
                    tape_tx,
                    event_tx,
                },
                serial,
                cmds,
                trajs,
                events,
                _far_ends: (serial_out, recycled, telem, tape),
                link_up: false,
                latest: None,
            }
        }

        /// One loop tick as `run_rt_thread` runs it: the serial message (if any), then intake, then the step.
        fn tick(&mut self, now: f64, fresh: Option<StatusSnapshot>) {
            if let Some(st) = fresh {
                assert!(
                    self.serial
                        .push(SerialToRt {
                            link_up: true,
                            status: Some(st),
                        })
                        .is_ok()
                );
            }
            intake(
                &mut self.engine,
                &mut self.ch,
                &mut self.link_up,
                &mut self.latest,
                now,
            );
            let _ = self.engine.step(TickInput {
                t: now,
                link_up: self.link_up,
                status: self.latest,
                emergency_stop: false,
            });
        }

        /// Off, Off, On, On: the engine reaches `MachineState::On` at the pose `q`.
        fn bring_on(&mut self, q: [f64; LEGS], t: &mut f64) {
            for k in 0..4u16 {
                *t += DT;
                let board = if k < 2 {
                    BoardState::Off
                } else {
                    BoardState::On
                };
                self.tick(*t, Some(status(k, board, *t, q)));
            }
            assert_eq!(self.engine.state, MachineState::On);
        }

        /// Stages a short trajectory under `ipc_id`.
        fn load(&mut self, ipc_id: u64) {
            let poses = (0..=64)
                .map(|k| [0.0, 0.0, 0.1 * (k as f64), 0.0, 0.0, 0.0])
                .collect();
            assert!(
                self.trajs
                    .push(StagedTrajectory {
                        ipc_id,
                        traj_id: ipc_id,
                        dt: DT,
                        poses,
                    })
                    .is_ok()
            );
        }

        fn cmd(&mut self, ipc_id: u64, cmd: EngineCmd) {
            assert!(
                self.cmds
                    .push(RtCommand {
                        ipc_id: Some(ipc_id),
                        cmd,
                    })
                    .is_ok()
            );
        }

        fn replies(&mut self) -> Vec<RtEvent> {
            let events = &mut self.events;
            std::iter::from_fn(|| events.pop().ok()).collect()
        }
    }

    #[test]
    fn a_start_drained_on_a_stall_tick_is_refused_and_the_next_one_runs() {
        let ik = symmetric_ik();
        let q0 = ik.solve(&ZERO_POSE, None, None).unwrap();
        let mut bench = Bench::new(ControlEngine::new(ik, None, 800.0, 200e-6, 1.0, 4096));
        let mut t = 0.0;
        bench.bring_on(q0, &mut t);

        // Loaded before the stall, so the start would pass the engine's own checks if it were applied.
        t += DT;
        bench.load(42);
        bench.tick(t, Some(status(10, BoardState::On, t, q0)));
        assert!(matches!(
            bench.replies().as_slice(),
            [RtEvent::TrajReply {
                id: 42,
                ok: true,
                ..
            }]
        ));

        // A stall: the clock jumps and no new status arrives. Both the load and the start drained on this tick are
        // refused, not acked and then discarded by the stall.
        t += 0.3;
        bench.load(8);
        bench.cmd(7, EngineCmd::StartTrajectory { start_t: 0.0 });
        bench.tick(t, None);
        assert!(matches!(
            bench.replies().as_slice(),
            [
                RtEvent::TrajReply {
                    id: 8,
                    ok: false,
                    ..
                },
                RtEvent::CmdReply {
                    id: 7,
                    ok: false,
                    ..
                }
            ]
        ));
        assert!(!matches!(bench.engine.mode, ControlMode::Trajectory { .. }));
        assert_eq!(bench.engine.state, MachineState::On);

        // The next tick runs: a fresh load and start are both applied, and the trajectory runs.
        t += DT;
        bench.load(9);
        bench.cmd(10, EngineCmd::StartTrajectory { start_t: 0.0 });
        bench.tick(t, Some(status(11, BoardState::On, t, q0)));
        assert!(matches!(
            bench.replies().as_slice(),
            [
                RtEvent::TrajReply {
                    id: 9,
                    ok: true,
                    ..
                },
                RtEvent::CmdReply {
                    id: 10,
                    ok: true,
                    ..
                }
            ]
        ));
        assert!(matches!(bench.engine.mode, ControlMode::Trajectory { .. }));
    }

    #[test]
    fn a_relabel_in_a_frame_drained_behind_a_later_one_of_the_same_tick_still_trips() {
        let ik = symmetric_ik();
        let q0 = ik.solve(&ZERO_POSE, None, None).unwrap();
        let mut bench = Bench::new(ControlEngine::new(ik, None, 800.0, 200e-6, 1.0, 4096));
        let mut t = 0.0;
        bench.bring_on(q0, &mut t);
        // Steady On frames, past the one-second settle of the first read.
        let mut seq: u16 = 4;
        while t < 1.2 {
            t += DT;
            bench.tick(t, Some(status(seq, BoardState::On, t, q0)));
            seq += 1;
        }
        // Two frames drained by one tick: the first reads leg 2 a whole turn on, 20 ms after the last judged frame; the
        // second, 1.25 ms later, reads the same. Judging the second alone spans 21.25 ms from the last judged read, which
        // the crank can cover at its top speed, so only the first frame's judgement trips.
        let mut turned = q0;
        turned[2] += TURN_RAD;
        let (a, b) = (t + 0.020, t + 0.020 + DT);
        let frames = [
            status(seq, BoardState::On, a, turned),
            status(seq + 1, BoardState::On, b, turned),
        ];
        for st in frames {
            assert!(
                bench
                    .serial
                    .push(SerialToRt {
                        link_up: true,
                        status: Some(st),
                    })
                    .is_ok()
            );
        }
        intake(
            &mut bench.engine,
            &mut bench.ch,
            &mut bench.link_up,
            &mut bench.latest,
            b,
        );
        let out = bench.engine.step(TickInput {
            t: b,
            link_up: bench.link_up,
            status: bench.latest,
            emergency_stop: false,
        });
        assert!(
            matches!(
                out.tripped,
                Some(GuardTrip::TurnRelabel { legs: 0b100, .. })
            ),
            "{:?}",
            out.tripped
        );
        assert_eq!(out.trips, 1);
        assert!(out.power_stop);
    }
}
