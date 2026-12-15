//! Thread 1 (`rt-tick`): dedicated 800 Hz hard-real-time control loop.
//!
//! Owns `ControlEngine` exclusively — zero mutexes, zero blocking I/O, and
//! zero heap allocations in the tick hot path.

use std::sync::Arc;
use std::sync::atomic::{AtomicBool, Ordering};
use std::thread;
use std::time::{Duration, Instant};

use rtrb::{Consumer, Producer};
use sp2_core::LEGS;
use sp2_core::engine::{ControlEngine, EngineCmd, MachineState, StatusSnapshot, TickInput};

use crate::os_rt::{elapsed_s, promote_rt_tick};
use crate::protocol::{IpcEvent, TapeSample, TelemetrySnapshot, board_state_code};
use crate::serial_io::{RtToSerial, SerialToRt};

const JITTER_RING: usize = 512;
const TELEM_STRIDE: u64 = 16; // 800 Hz / 16 = 50 Hz telemetry frames

/// Staged trajectory sent from `ipc-bridge` to `rt-tick` before `StartTrajectory`.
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
    pub cmd_rx: Consumer<EngineCmd>,
    pub traj_rx: Consumer<StagedTrajectory>,
    pub telem_tx: Producer<TelemetrySnapshot>,
    pub tape_tx: Producer<TapeSample>,
    pub event_tx: Producer<IpcEvent>,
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

pub fn run_rt_thread(
    mut engine: ControlEngine,
    origin: Instant,
    shutdown: Arc<AtomicBool>,
    estop: Arc<AtomicBool>,
    mut ch: RtChannels,
) {
    if let Err(msg) = promote_rt_tick(engine.rate_hz) {
        eprintln!("sp2-daemon rt-tick: {msg} (continuing at default scheduler class)");
    }

    let period_s = 1.0 / engine.rate_hz;
    let mut next_t = elapsed_s(origin) + period_s;
    let mut link_up = false;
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
        while let Ok(s) = ch.serial_rx.pop() {
            link_up = s.link_up;
            if s.status.is_some() {
                latest_status = s.status;
            }
            if !link_up {
                latest_status = None;
            }
        }

        // 2. Stage any newly uploaded trajectory (only sent between moves).
        while let Ok(st) = ch.traj_rx.pop() {
            let ok = engine.traj.load(st.traj_id, st.dt, &st.poses);
            let text = if ok {
                format!("loaded {} samples", st.poses.len())
            } else {
                "trajectory invalid or exceeds capacity".to_string()
            };
            let _ = ch.event_tx.push(IpcEvent::Reply {
                id: st.ipc_id,
                ok,
                text,
            });
        }

        // 3. Apply non-blocking IPC engine commands.
        while let Ok(cmd) = ch.cmd_rx.pop() {
            let _ = engine.apply_cmd(cmd);
        }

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

        // 6. Emit serial output (non-blocking push into rtrb).
        if out.power_stop {
            let _ = ch.serial_tx.push(RtToSerial::PowerStop);
        } else if let Some(q) = out.send_q {
            let _ = ch.serial_tx.push(RtToSerial::Target { tag_s: now, q });
        }

        // 7. Emit trip event if a new guard trip occurred.
        if out.trips > prev_trips {
            prev_trips = out.trips;
            if let Some(trip) = out.tripped {
                let _ = ch.event_tx.push(IpcEvent::Trip {
                    reason: trip.to_string(),
                });
            }
        }

        // 8. Stream 800 Hz tape sample (drop if consumer lags — never block RT!).
        let _ = ch.tape_tx.push(TapeSample {
            t_s: now,
            q_cmd: core::array::from_fn(|i| out.q_cmd[i] as f32),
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
                | (u8::from(out.tripped.is_some()) << 5);
            let _ = ch.telem_tx.push(TelemetrySnapshot {
                t_s: now,
                state: out.state,
                board_state: board_state_code(latest_status.map(|s| s.board_state)),
                mode_kind: out.mode_kind,
                qok: latest_status.map_or(0, |s| s.qok),
                flags,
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
