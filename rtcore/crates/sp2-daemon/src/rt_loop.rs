//! Thread 1 (`rt-tick`): dedicated 800 Hz hard-real-time control loop.
//!
//! Owns `ControlEngine` exclusively — zero mutexes, zero blocking I/O, and
//! zero heap allocations or deallocations in the tick hot path.

use std::sync::Arc;
use std::sync::atomic::{AtomicBool, Ordering};
use std::thread;
use std::time::{Duration, Instant};

use rtrb::{Consumer, Producer};
use sp2_core::LEGS;
use sp2_core::engine::{
    ControlEngine, ControlMode, EngineCmd, MachineState, StatusSnapshot, TickInput,
};
use sp2_core::wire::Target;

use crate::os_rt::{elapsed_s, promote_rt_tick};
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

pub fn run_rt_thread(
    mut engine: ControlEngine,
    origin: Instant,
    shutdown: Arc<AtomicBool>,
    estop: Arc<AtomicBool>,
    power_stop_pending: Arc<AtomicBool>,
    mut ch: RtChannels,
) {
    if let Err(msg) = promote_rt_tick(engine.rate_hz) {
        eprintln!("sp2-daemon rt-tick: {msg} (continuing at default scheduler class)");
    }

    let period_s = 1.0 / engine.rate_hz;
    let mut next_t = elapsed_s(origin) + period_s;
    let mut link_up = false;
    let mut motion_epoch = 0;
    let mut motion_held = false;
    let mut latest_status: Option<StatusSnapshot> = None;
    let mut ticks: u64 = 0;
    let mut prev_state = MachineState::Disconnected;
    let mut prev_trips: u64 = 0;
    let mut jitter = JitterStats::new();

    while !shutdown.load(Ordering::Relaxed) {
        sleep_until(origin, next_t, &shutdown);
        if shutdown.load(Ordering::Relaxed) {
            break;
        }
        let now = elapsed_s(origin);
        let late_s = (now - next_t).max(0.0);
        let behind = late_s >= period_s;
        jitter.record((late_s * 1e3) as f32, behind);
        next_t = if behind {
            now + period_s
        } else {
            next_t + period_s
        };

        // 1. Drain latest serial status (always keep freshest snapshot).
        let mut interrupted = false;
        while let Ok(s) = ch.serial_rx.pop() {
            interrupted |= link_up && (!s.link_up || (!motion_held && s.motion_held));
            link_up = s.link_up;
            motion_epoch = s.motion_epoch;
            motion_held = s.motion_held;
            if s.status.is_some() {
                latest_status = s.status;
            }
            if !link_up {
                latest_status = None;
            }
        }
        if interrupted {
            engine.invalidate_motion();
        }
        let driving_allowed = link_up && !interrupted && !motion_held;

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

        // 4. Consume atomic emergency stop flag (set by IPC Stop or client EOF).
        let emergency = estop.swap(false, Ordering::AcqRel);

        // 5. Run one deterministic zero-alloc control step.
        let out = engine.step(TickInput {
            t: now,
            link_up: driving_allowed,
            status: latest_status,
            emergency_stop: emergency,
        });
        ticks += 1;

        // 6. Emit serial output: power_stop uses an atomic latch so it can NEVER be dropped.
        if out.power_stop {
            power_stop_pending.store(true, Ordering::Release);
            let _ = ch.serial_tx.push(RtToSerial::PowerStop);
        } else if let Some(q) = out.send_q {
            let _ = ch.serial_tx.push(RtToSerial::Target(Target { tag_s: now, q, epoch: motion_epoch }));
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

fn sleep_until(origin: Instant, target_s: f64, shutdown: &AtomicBool) {
    loop {
        if shutdown.load(Ordering::Relaxed) {
            return;
        }
        let rem = target_s - elapsed_s(origin);
        if rem <= 0.0 {
            return;
        }
        let slice = rem.min(0.05);
        thread::sleep(Duration::from_secs_f64(slice));
    }
}
