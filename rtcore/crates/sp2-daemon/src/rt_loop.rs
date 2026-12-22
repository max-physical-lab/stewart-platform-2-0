//! Thread 1 (`rt-tick`): dedicated 800 Hz hard-real-time control loop.
//!
//! Owns `ControlEngine` exclusively — zero mutexes, zero blocking I/O, and
//! zero heap allocations or deallocations in the tick hot path.

use std::sync::Arc;
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::thread;
use std::time::Duration;

use rtrb::{Consumer, Producer};

use crate::event_tx::EventTx;
use sp2_core::LEGS;
use sp2_core::engine::{
    Abandon, ControlEngine, ControlMode, EngineCmd, ImuFeed, MachineState, StatusSnapshot,
    TickInput, TickOutput, TrajectoryStore,
};
use sp2_core::kin::CrankIK;
use sp2_core::safety::GuardTrip;
use sp2_core::tag_grid::LATE_REBASE_FRACTION;

use crate::diag::warn;
use crate::link_clock::{LinkTime, monotonic_s};
use crate::link_stats::LinkStats;
use crate::os_rt::promote_rt_tick;
use crate::protocol::{
    RtAction, RtCommand, RtEvent, TapeSample, TelemetrySnapshot, board_state_code, pack_drives,
};
use crate::serial_io::{RtToSerial, SerialToRt};
use crate::stop_owed::{StopCause, StopSignal};

const JITTER_RING: usize = 512;
const TELEM_STRIDE: u64 = 16; // 800 Hz / 16 = 50 Hz telemetry frames
const MAX_RECOVERY_LEASE_S: f64 = 0.30;

/// Staged trajectory sent from `ipc-bridge` to `rt-tick` before `StartTrajectory`.
/// Returned via `traj_recycle_tx` so `rt-tick` NEVER deallocates the `Vec`.
#[derive(Debug)]
pub struct StagedTrajectory {
    ipc_id: u64,
    traj_id: u64,
    dt: f64,
    poses: Vec<[f64; LEGS]>,
    recovery: bool,
    /// `spline_curvature(&poses)`, solved where the plan is staged (`new`, the only constructor: the fields are private, so a plan never
    /// carries another plan's curvature), so `rt-tick` only copies.
    curv: Vec<[f64; LEGS]>,
}

impl StagedTrajectory {
    pub fn new(
        ipc_id: u64,
        traj_id: u64,
        dt: f64,
        poses: Vec<[f64; LEGS]>,
        recovery: bool,
    ) -> Self {
        let curv = sp2_core::engine::spline_curvature(&poses);
        Self {
            ipc_id,
            traj_id,
            dt,
            poses,
            recovery,
            curv,
        }
    }

    pub fn poses(&self) -> &[[f64; LEGS]] {
        &self.poses
    }

    /// The first tick of this plan, as the RT loop stores it, that the crank model cannot reach (`TrajectoryStore::first_unreachable_tick`).
    /// `None` when the store refuses the plan: the RT loop then reports it invalid.
    pub fn first_unreachable_tick(&self, ik: &CrankIK, rate_hz: f64) -> Option<(f64, usize)> {
        let mut store = TrajectoryStore::with_capacity(self.poses.len());
        if !store.load(self.traj_id, self.dt, &self.poses, &self.curv) {
            return None;
        }
        store.first_unreachable_tick(ik, rate_hz)
    }
}

pub struct RtChannels {
    pub serial_rx: Consumer<SerialToRt>,
    pub imu_rx: Consumer<ImuFeed>,
    pub serial_tx: EventTx<RtToSerial>,
    pub cmd_rx: Consumer<RtCommand>,
    pub traj_rx: Consumer<StagedTrajectory>,
    pub traj_recycle_tx: Producer<StagedTrajectory>,
    pub telem_tx: Producer<TelemetrySnapshot>,
    pub tape_tx: Producer<TapeSample>,
    /// Tape samples the ring had no room for, since the daemon started: counted here, with or without a client; each client is told the
    /// count since it connected (ipc.rs `TapeDrops`).
    pub tape_dropped: Arc<AtomicU64>,
    /// Telemetry snapshots the ring had no room for, since the daemon started (#1675): the host is told the total with each HEALTH
    /// frame (protocol.rs `HealthEvent`), so a stalled ipc consumer shows as a stale frame with a number on it, never silently.
    pub telem_dropped: Arc<AtomicU64>,
    /// The engine's tube overflow (`TickOutput::tube_overflow`, #1675) as of the last tick: stored here each tick, told to the host
    /// with each HEALTH frame.
    pub tube_overflow: Arc<AtomicU64>,
    /// The link's counters the serial thread keeps: each telemetry frame carries them (#1325).
    pub link_stats: Arc<LinkStats>,
    pub event_tx: EventTx<RtEvent>,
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
        EngineCmd::SetCalZero(_) => "cal set",
    }
}

/// The link as the loop last heard it: up, and whether the board reports its host-silence hold (SC3, #1199).
#[derive(Debug, Clone, Copy, Default)]
struct LinkFlags {
    up: bool,
    held: bool,
    recovery: Option<RecoveryPlan>,
}

#[derive(Debug, Clone, Copy)]
struct RecoveryPlan {
    id: u64,
    expires_at: Option<f64>,
    completed: bool,
}

impl LinkFlags {
    fn cancel_recovery(&mut self) {
        if let Some(plan) = &mut self.recovery {
            plan.expires_at = Some(0.0); // spent; only a new upload can arm it again
            plan.completed = false;
        }
    }
}

#[derive(Clone, Copy)]
struct StepTimes {
    tag: f64,
    link: f64,
    mono: f64,
}

fn valid_recovery_lease(mono: f64, expires_at: f64) -> bool {
    let remaining = expires_at - mono;
    remaining > 0.0 && remaining <= MAX_RECOVERY_LEASE_S
}

fn running_trajectory(engine: &ControlEngine, id: u64) -> bool {
    matches!(engine.mode, ControlMode::Trajectory { id: active, .. } if active == id)
}

fn expire_recovery(engine: &mut ControlEngine, flags: &LinkFlags, mono: f64) -> bool {
    let Some(plan) = flags.recovery else {
        return false;
    };
    if let Some(deadline) = plan.expires_at
        && (!mono.is_finite() || mono >= deadline)
        && running_trajectory(engine, plan.id)
    {
        engine.invalidate_motion(Abandon::RecoveryEvidenceExpired);
        return true;
    }
    false
}

fn recovery_command(
    engine: &mut ControlEngine,
    flags: &mut LinkFlags,
    time: StepTimes,
    traj_id: u64,
    expires_at: f64,
    start: bool,
) -> bool {
    let Some(plan) = flags.recovery.as_mut().filter(|plan| plan.id == traj_id) else {
        return false;
    };
    if plan.completed {
        return !start; // the host still monitors until the platform settles at Home
    }
    if !valid_recovery_lease(time.mono, expires_at) {
        return false;
    }
    if start {
        if plan.expires_at.is_some()
            || engine.traj.id() != traj_id
            || !matches!(engine.mode, ControlMode::Hold { .. })
            || !engine.apply_cmd(EngineCmd::StartTrajectory { start_t: time.tag })
        {
            return false;
        }
        engine.trim.frozen = true;
    } else if !running_trajectory(engine, traj_id)
        || !plan.expires_at.is_some_and(|prior| expires_at > prior)
    {
        return false;
    }
    plan.expires_at = Some(expires_at);
    true
}

/// Steps 1–3 of one tick: fold in the serial status (every STATUS frame judged, the freshest kept), stage uploaded
/// trajectories and apply the IPC commands.
/// A link loss or a host stall on this tick refuses the drive commands and trajectory loads drained with it. So does a host-silence hold
/// the board reports (`held`, SC3 #1199): the motion under way is abandoned when it begins, and none starts until a MOTION ends it.
fn intake(
    engine: &mut ControlEngine,
    ch: &mut RtChannels,
    flags: &mut LinkFlags,
    latest_status: &mut Option<StatusSnapshot>,
    time: StepTimes,
    stop_pending: bool,
) -> bool {
    // 1. Drain serial status. Each STATUS frame is judged by the turn judge as it is drained (`judge_arrival`), so a
    // tick that drains several loses none of them; the freshest one is this tick's status.
    while let Ok(feed) = ch.imu_rx.pop() {
        engine.feed_imu(feed);
    }
    let mut interrupted = false;
    while let Ok(s) = ch.serial_rx.pop() {
        interrupted |= flags.up && !s.link_up;
        interrupted |= s.link_up && s.held && !flags.held;
        flags.up = s.link_up;
        flags.held = s.link_up && s.held;
        if let Some(st) = s.status.filter(|_| flags.up) {
            engine.judge_arrival(&st);
            *latest_status = Some(st);
        }
        if !flags.up {
            *latest_status = None;
        }
    }
    if interrupted {
        engine.invalidate_motion(Abandon::LinkInterrupted);
    }
    // A host stall abandons motion before anything drained on this tick is applied (see `observe_clock`).
    let stalled = engine.observe_clock(time.link);
    let expired = expire_recovery(engine, flags, time.mono);
    let mut recovery_stop = expired;
    let mut driving_allowed =
        flags.up && !interrupted && !stalled && !expired && !flags.held && !stop_pending;
    if !driving_allowed {
        flags.cancel_recovery();
    }

    // 2. Stage uploaded trajectory (refuse mid-trajectory; recycle Vec off-RT).
    while let Ok(st) = ch.traj_rx.pop() {
        let busy = matches!(engine.mode, ControlMode::Trajectory { .. });
        let samples = st.poses.len();
        let ok =
            driving_allowed && !busy && engine.traj.load(st.traj_id, st.dt, &st.poses, &st.curv);
        if ok {
            flags.recovery = st.recovery.then_some(RecoveryPlan {
                id: st.traj_id,
                expires_at: None,
                completed: false,
            });
        }
        let _ = ch.event_tx.push(RtEvent::TrajReply {
            id: st.ipc_id,
            ok,
            samples,
            busy,
            not_driving: !driving_allowed,
        });
        // Send StagedTrajectory back to ipc-bridge for deallocation off the RT thread.
        let _ = ch.traj_recycle_tx.push(st);
    }

    // 3. Apply non-blocking IPC engine commands and report real engine ACK.
    while let Ok(req) = ch.cmd_rx.pop() {
        let (ok, code) = match req.action {
            RtAction::Engine(cmd) => {
                let ok = match cmd {
                    EngineCmd::StartTrajectory { .. } => {
                        driving_allowed
                            && flags.recovery.is_none()
                            && engine.apply_cmd(EngineCmd::StartTrajectory { start_t: time.tag })
                    }
                    EngineCmd::SetPoseTarget { .. } => {
                        let recovering = flags
                            .recovery
                            .is_some_and(|plan| running_trajectory(engine, plan.id));
                        driving_allowed && !recovering && engine.apply_cmd(cmd)
                    }
                    EngineCmd::Hold | EngineCmd::Stop => {
                        if flags.recovery.is_some() {
                            recovery_stop |= flags
                                .recovery
                                .is_some_and(|plan| running_trajectory(engine, plan.id));
                            flags.cancel_recovery();
                            driving_allowed = false;
                        }
                        engine.apply_cmd(cmd)
                    }
                    _ => engine.apply_cmd(cmd),
                };
                (ok, cmd_reply_code(cmd, ok))
            }
            RtAction::StartRecovery {
                traj_id,
                expires_at,
            } => (
                driving_allowed && recovery_command(engine, flags, time, traj_id, expires_at, true),
                "start recovery",
            ),
            RtAction::RenewRecovery {
                traj_id,
                expires_at,
            } => (
                driving_allowed
                    && recovery_command(engine, flags, time, traj_id, expires_at, false),
                "renew recovery",
            ),
        };
        if let Some(id) = req.ipc_id {
            let _ = ch.event_tx.push(RtEvent::CmdReply { id, ok, code });
        }
    }
    recovery_stop
}

/// Steps 1–5 of one tick: `intake`, the emergency-stop flag, one control step. With the step's output comes the cause of the stop it
/// decides (`power_stop`): the flag's, raised by the IPC thread, or a trip when the engine tripped on its own (#1303). The tick's two times arrive here and go to the engine
/// as they are: protocol time `now` (the tag) and link time `link_now` (what is judged on the plant's clock). The loop and the tests
/// both run a tick through this, so a swap of the two shows in a test.
fn control_step(
    engine: &mut ControlEngine,
    ch: &mut RtChannels,
    flags: &mut LinkFlags,
    latest_status: &mut Option<StatusSnapshot>,
    estop: &AtomicU64,
    time: StepTimes,
) -> (TickOutput, Option<StopSignal>) {
    // 1–3. Serial status, trajectory loads and IPC commands (see `intake`).
    let recovery_stop = intake(
        engine,
        ch,
        flags,
        latest_status,
        time,
        estop.load(Ordering::Acquire) != 0,
    );

    // 4. Consume atomic emergency stop flag (set by IPC Stop or client EOF): its cause, 0 for none.
    let emergency = estop.swap(0, Ordering::AcqRel);
    let emergency = if emergency == 0 && recovery_stop {
        StopCause::Recovery as u64
    } else {
        emergency
    };
    if emergency != 0 {
        flags.cancel_recovery();
    }

    // 5. Run one deterministic zero-alloc control step.
    let recovering = flags
        .recovery
        .is_some_and(|plan| running_trajectory(engine, plan.id));
    let out = engine.step(TickInput {
        t: time.tag,
        link_t: time.link,
        link_up: flags.up,
        status: *latest_status,
        emergency_stop: emergency != 0,
    });
    ch.tube_overflow.store(out.tube_overflow, Ordering::Relaxed);
    let cause = out.power_stop.then(|| {
        StopSignal::from_word(emergency).unwrap_or(StopSignal {
            cause: StopCause::Trip,
            token: 0,
        })
    });
    if recovering
        && let Some(plan) = &mut flags.recovery
        && !running_trajectory(engine, plan.id)
    {
        plan.completed = emergency == 0
            && cause.is_none()
            && !engine.traj.is_empty() // invalidation discards the staged path
            && out.state == MachineState::On;
    }
    (out, cause)
}

/// How many of the engine's one-shot events have been told (each `TickOutput` count is the engine's running total).
#[derive(Default)]
struct Told {
    trips: u64,
    abandons: u64,
    tube_streaks: u64,
    gyro_blinds: u64,
}

impl Told {
    /// Queues, for each total that rose, the event it stands for: a trip, a motion abandoned (the host's move ends `dropped` with the reason, not run
    /// out and read `short`, #1525), the first tick of an excursion out of the certified tube (#1539), a gyro blind that outlasted a refill.
    fn push_new(&mut self, out: &TickOutput, event_tx: &mut EventTx<RtEvent>) {
        if out.trips > self.trips {
            self.trips = out.trips;
            if let Some(trip) = out.tripped {
                let _ = event_tx.push(RtEvent::Trip(trip));
            }
        }
        if out.abandons > self.abandons {
            self.abandons = out.abandons;
            if let Some(abandoned) = out.abandoned {
                let _ = event_tx.push(RtEvent::Abandoned(abandoned));
            }
        }
        if out.tube_streaks > self.tube_streaks {
            self.tube_streaks = out.tube_streaks;
            if let Some(exit) = out.tube_exit {
                let _ = event_tx.push(RtEvent::TubeExit(exit));
            }
        }
        if out.gyro_blinds > self.gyro_blinds {
            self.gyro_blinds = out.gyro_blinds;
            if let Some(note) = out.gyro_blind {
                let _ = event_tx.push(RtEvent::GyroBlind(note));
            }
        }
    }
}

/// Offer one telemetry snapshot to the ipc thread: a full ring drops it and counts it (#1675), as a tape sample's drop is
/// counted — never block the RT loop, never lose one unseen. The host is told the total with each HEALTH frame.
fn push_telemetry(ch: &mut RtChannels, snap: TelemetrySnapshot) {
    if ch.telem_tx.push(snap).is_err() {
        ch.telem_dropped.fetch_add(1, Ordering::Relaxed);
    }
}

pub fn run_rt_thread(
    mut engine: ControlEngine,
    mut link: LinkTime,
    shutdown: Arc<AtomicBool>,
    estop: Arc<AtomicU64>,
    power_stop_pending: Arc<AtomicU64>,
    mut ch: RtChannels,
) {
    match promote_rt_tick(engine.rate_hz) {
        Ok(class) => warn(&format!("sp2-daemon rt-tick: scheduling class {class}")),
        Err(msg) => warn(&format!(
            "sp2-daemon rt-tick: {msg} (continuing without the full real-time class)"
        )),
    }

    let period_s = 1.0 / engine.rate_hz;
    // The loop keeps time on link time: a tick's tag, its pacing and the plant's STATUS times are then one clock, and the board's clock fit
    // (θ = (off − up) / 2, `off` against the tags, `up` against link time) has no clock of its own to be wrong by. Wall time is the telemetry's
    // stamp (`t_s`, `rx_s` of a HEALTH frame), which the host maps with its own offset. At scale 1 and with no clock file the two are one.
    let (start_s, start_raw) = link.tick_pair();
    let mut next_t = start_s + period_s;
    // (the last tick's time, and whether it was read from the file: what `clock_resumed` compares the next with)
    let mut last_tick = (start_s, start_raw.is_finite());
    let mut link_flags = LinkFlags::default();
    let mut latest_status: Option<StatusSnapshot> = None;
    let mut ticks: u64 = 0;
    let mut prev_state = MachineState::Disconnected;
    let mut told = Told::default();
    let mut jitter = JitterStats::new();

    while !shutdown.load(Ordering::Relaxed) {
        sleep_until(&mut link, next_t, &shutdown);
        if shutdown.load(Ordering::Relaxed) {
            break;
        }
        let (woke_link, link_now) = link.tick_pair();
        let wall_s = sp2_core::wire::tag_time(link.wall_s());
        let resumed = clock_resumed(last_tick, (woke_link, link_now.is_finite()));
        let TickTimes {
            now,
            late_s,
            behind,
            next_t: due,
        } = tick_times(woke_link, next_t, period_s, resumed);
        last_tick = (woke_link, link_now.is_finite());
        // (the jitter is the host's to read in wall ms: link seconds late over the scale the link clock runs at; a clock that resumed has no
        // lateness, the time having moved by the clock and not by the loop)
        if !resumed {
            jitter.record((late_s / link.scale_hint() * 1e3) as f32, behind);
        }
        next_t = due;
        // `link_now` is what is judged on the plant's clock (a TTL, a host stall, a STATUS sample's age): the tick's own time, unrounded; NaN while
        // the file cannot be read, as before: a status judged at NaN is stale. The tag and the pacing carry on through such a gap.

        // 1–5. One tick of intake and control (see `control_step`).
        let (out, stop) = control_step(
            &mut engine,
            &mut ch,
            &mut link_flags,
            &mut latest_status,
            &estop,
            StepTimes {
                tag: now,
                link: link_now,
                mono: monotonic_s(),
            },
        );
        ticks += 1;

        // 6. Emit serial output: power_stop uses an atomic latch so it can NEVER be dropped.
        if let Some(signal) = stop {
            signal.raise_on(&power_stop_pending);
            let _ = ch.serial_tx.push(RtToSerial::PowerStop(signal));
        } else if let Some(q) = out.send_q {
            let _ = ch.serial_tx.push(RtToSerial::Target { tag_s: now, q });
        }

        // 7. Tell the engine's one-shot events (formatted off-RT in ipc-bridge).
        told.push_new(&out, &mut ch.event_tx);

        // 8. Stream 800 Hz tape sample (a full ring drops the sample, and counts it: never block RT, never lose one unseen).
        let q_wire = out.send_q.unwrap_or(out.q_cmd);
        let sample = TapeSample {
            t_s: wall_s,
            q_cmd: core::array::from_fn(|i| q_wire[i] as f32),
            q_read: core::array::from_fn(|i| out.q_read[i] as f32),
            status_seq: latest_status.map_or(0, |s| s.seq),
            board_state: board_state_code(latest_status.map(|s| s.board_state)),
            qok: latest_status.map_or(0, |s| s.qok),
            t_read: board_clock(latest_status.as_ref()).0,
            link_s: link_now,
            pose: out.pose,
        };
        if ch.tape_tx.push(sample).is_err() {
            ch.tape_dropped.fetch_add(1, Ordering::Relaxed);
        }

        // 9. Emit telemetry snapshot at 50 Hz or immediately on state transition.
        if ticks.is_multiple_of(TELEM_STRIDE) || out.state != prev_state {
            prev_state = out.state;
            let (p50, p99, max) = jitter.summary();
            let flags = u8::from(link_flags.up)
                | (u8::from(out.unreachable) << 1)
                | (u8::from(out.lost_pose) << 2)
                | (u8::from(out.stream_expired) << 3)
                | (u8::from(engine.is_trim_frozen()) << 4)
                | (u8::from(out.tripped.is_some()) << 5)
                | (u8::from(latest_status.is_some_and(|s| s.clearable)) << 6)
                | (u8::from(matches!(out.tripped, Some(GuardTrip::GyroResidual { .. }))) << 7);
            let drives_packed = latest_status.map_or(0x0555, |s| pack_drives(s.drives));
            let back_byte = latest_status
                .and_then(|s| s.back_mask)
                .map_or(0, |m| 0x80 | (m & 0x3F));
            let link_counts = ch.link_stats.counts();
            let snap = TelemetrySnapshot {
                t_s: wall_s,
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
                theta_s: engine.clock.known_theta(),
                jitter_p50_ms: p50,
                jitter_p99_ms: p99,
                jitter_max_ms: max,
                ticks,
                overruns: jitter.overruns,
                trips: out.trips,
                cfg: latest_status.map_or(0, |s| s.cfg),
                t_read: board_clock(latest_status.as_ref()).0,
                board_now_s: board_clock(latest_status.as_ref()).1,
                board_off_s: board_clock(latest_status.as_ref()).2,
                link_s: link_now,
                spacing_violations: out.spacing_violations,
                relabels: out.relabels,
                link: link_counts,
                crank_shortfalls: out.crank_shortfalls,
                crank_unverified: out.crank_unverified,
                crank_budget_out: out.crank_budget_out,
                abandons: out.abandons,
                resynced: out.resynced,
                tube_exits: out.tube_exits,
                gyro_resid_deg: out.gyro_resid_deg,
                gyro_state: out.gyro_state.code(),
            };
            push_telemetry(&mut ch, snap);
        }
    }
}

/// The board's clock in the latest STATUS, as the telemetry and the tape carry it: each drive's encoder read time, the STATUS's `now` and `off`
/// (G474 s; NaN with no STATUS). Raw: the host masks the legs qok does not set (#1327: the host once stamped every drive with the tick's time).
fn board_clock(st: Option<&StatusSnapshot>) -> ([f64; LEGS], f64, f64) {
    st.map_or(([f64::NAN; LEGS], f64::NAN, f64::NAN), |s| {
        (s.t_s, s.now_s, s.off_s)
    })
}

/// The times of one tick, from the link time the loop woke at (`link_s`) and the link time it was due.
struct TickTimes {
    /// The time the tick's pose is computed at, stamped on the TARGET: the link time on the tag's whole-us grid.
    now: f64,
    /// How late the tick woke (never negative).
    late_s: f64,
    /// Whether the loop missed a whole period: the overrun the telemetry counts.
    behind: bool,
    /// When the next tick is due: the old grid's, or `wall + period` once the tick was `period / 2` late (so no two tags are closer than
    /// half a period: a few us apart, the board reads the f32 rounding of q as acceleration, max-physical-lab/stewart-platform-2-0#1463).
    next_t: f64,
}

/// Whether the loop's clock resumed between two ticks, `(time, read from the file)` each: the time is not after the last tick's (the file
/// read again behind a time carried through a read error), or it is the file's after a time that was carried (the daemon's wall clock before
/// the first good read, which the file's link time can be far ahead of or behind: max-physical-lab/stewart-platform-2-0#1485). The
/// time moved by the clock, not by the loop: the tick has no lateness (no overrun, no jitter), and the next is due a period on from it.
fn clock_resumed(last: (f64, bool), now: (f64, bool)) -> bool {
    now.0 <= last.0 || now.0.is_nan() || (now.1 && !last.1)
}

fn tick_times(link_s: f64, next_t: f64, period_s: f64, resumed: bool) -> TickTimes {
    let now = sp2_core::wire::tag_time(link_s);
    if resumed {
        return TickTimes {
            now,
            late_s: 0.0,
            behind: false,
            next_t: link_s + period_s,
        };
    }
    let late_s = (link_s - next_t).max(0.0);
    let behind = late_s >= period_s;
    TickTimes {
        now,
        late_s,
        behind,
        next_t: if late_s >= period_s * LATE_REBASE_FRACTION {
            link_s + period_s
        } else {
            next_t + period_s
        },
    }
}

/// Sleep until link time `target_s`: wall sleeps of what is left over the scale the link clock runs at, in slices, and re-read each time (a
/// link time the emulator holds keeps the loop waiting, as the Python runner's clock does).
fn sleep_until(link: &mut LinkTime, target_s: f64, shutdown: &AtomicBool) {
    loop {
        if shutdown.load(Ordering::Relaxed) {
            return;
        }
        let rem = target_s - link.tick_s();
        if rem <= 0.0 {
            return;
        }
        let slice = (rem / link.scale_hint()).min(0.05);
        thread::sleep(Duration::from_secs_f64(slice));
    }
}

#[cfg(test)]
mod tests {
    #![allow(clippy::unwrap_used, clippy::expect_used, clippy::panic)]

    use rtrb::RingBuffer;
    use sp2_core::engine::ModeKind;
    use sp2_core::kin::ZERO_POSE;
    use sp2_core::safety::turnjump::TURN_RAD;
    use sp2_core::wire::{BoardState, DriveState, QOK_ALL};

    use super::*;
    use crate::protocol::IpcEvent;
    use crate::rig::symmetric_ik;

    const DT: f64 = 1.0 / 800.0;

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

    #[test]
    fn the_board_clock_is_each_drives_read_time_and_the_statuss_now_and_off_and_nan_with_no_status()
    {
        let mut st = status(3, BoardState::On, 2.0, [0.0; LEGS]);
        st.t_s = [1.0, 1.5, 1.25, 1.75, 1.125, 1.875]; // (each drive read at its own time, none at `now`)
        st.qok = 0b11_1110; // (raw: leg 0's is the host's to mask)
        st.off_s = -0.25;
        assert_eq!(board_clock(Some(&st)), (st.t_s, 2.0, -0.25));
        let (t, now, off) = board_clock(None);
        assert!(t.iter().all(|x| x.is_nan()) && now.is_nan() && off.is_nan());
    }

    /// The daemon's channels, with the test holding the near ends it feeds and the far ends it reads.
    struct Bench {
        engine: ControlEngine,
        ch: RtChannels,
        serial: Producer<SerialToRt>,
        cmds: Producer<RtCommand>,
        trajs: Producer<StagedTrajectory>,
        imu: Producer<ImuFeed>,
        events: Consumer<RtEvent>,
        _far_ends: (
            Consumer<RtToSerial>,
            Consumer<StagedTrajectory>,
            Consumer<TelemetrySnapshot>,
            Consumer<TapeSample>,
        ),
        flags: LinkFlags,
        latest: Option<StatusSnapshot>,
        estop: AtomicU64,
        /// The cause of the stop the last tick decided (`control_step`).
        stop: Option<StopCause>,
    }

    impl Bench {
        fn new(engine: ControlEngine) -> Self {
            let (serial, serial_rx) = RingBuffer::new(64);
            let (imu, imu_rx) = RingBuffer::new(64);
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
                    imu_rx,
                    serial_tx: EventTx::new(
                        serial_tx,
                        std::sync::Arc::new(std::sync::atomic::AtomicU64::new(0)),
                    ),
                    cmd_rx,
                    traj_rx,
                    traj_recycle_tx,
                    telem_tx,
                    tape_tx,
                    tape_dropped: Arc::new(AtomicU64::new(0)),
                    telem_dropped: Arc::new(AtomicU64::new(0)),
                    tube_overflow: Arc::new(AtomicU64::new(0)),
                    link_stats: Arc::new(LinkStats::default()),
                    event_tx: EventTx::new(event_tx, Arc::new(AtomicU64::new(0))),
                },
                serial,
                cmds,
                trajs,
                imu,
                events,
                _far_ends: (serial_out, recycled, telem, tape),
                flags: LinkFlags::default(),
                latest: None,
                estop: AtomicU64::new(0),
                stop: None,
            }
        }

        /// One loop tick as `run_rt_thread` runs it: the serial message (if any), then intake, then the step.
        fn tick(&mut self, now: f64, fresh: Option<StatusSnapshot>) {
            self.tick_at(now, now, fresh);
        }

        /// The same tick with the link clock at `link_now`, which is not the tag `now` (the plant's clock holds or runs ahead).
        fn tick_at(
            &mut self,
            now: f64,
            link_now: f64,
            fresh: Option<StatusSnapshot>,
        ) -> TickOutput {
            self.tick_full(now, link_now, fresh, false)
        }

        /// A tick whose status comes with the board's host-silence hold flag (SC3, #1199).
        fn tick_held(&mut self, now: f64, fresh: Option<StatusSnapshot>, held: bool) {
            let _ = self.tick_full(now, now, fresh, held);
        }

        fn tick_full(
            &mut self,
            now: f64,
            link_now: f64,
            fresh: Option<StatusSnapshot>,
            held: bool,
        ) -> TickOutput {
            if let Some(st) = fresh {
                assert!(
                    self.serial
                        .push(SerialToRt {
                            link_up: true,
                            status: Some(st),
                            held,
                        })
                        .is_ok()
                );
            }
            let (out, stop) = control_step(
                &mut self.engine,
                &mut self.ch,
                &mut self.flags,
                &mut self.latest,
                &self.estop,
                StepTimes {
                    tag: now,
                    link: link_now,
                    mono: now,
                },
            );
            self.stop = stop.map(|signal| signal.cause);
            out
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
            self.load_plan(ipc_id, false);
        }

        fn load_plan(&mut self, ipc_id: u64, recovery: bool) {
            let poses = (0..=64)
                .map(|k| {
                    let step = f64::from(k);
                    let z = if recovery {
                        1.0e-6 * step * step
                    } else {
                        0.1 * step
                    };
                    [0.0, 0.0, z, 0.0, 0.0, 0.0]
                })
                .collect();
            assert!(
                self.trajs
                    .push(StagedTrajectory::new(ipc_id, ipc_id, DT, poses, recovery))
                    .is_ok()
            );
        }

        fn cmd(&mut self, ipc_id: u64, cmd: EngineCmd) {
            self.action(ipc_id, RtAction::Engine(cmd));
        }

        fn action(&mut self, ipc_id: u64, action: RtAction) {
            assert!(
                self.cmds
                    .push(RtCommand {
                        ipc_id: Some(ipc_id),
                        action,
                    })
                    .is_ok()
            );
        }

        fn replies(&mut self) -> Vec<RtEvent> {
            let events = &mut self.events;
            std::iter::from_fn(|| events.pop().ok()).collect()
        }
    }

    /// The counts a plate turning at `rate` (rad/s, plate frame) reads, bias included.
    fn gyro_counts(rate: [f64; 3]) -> [i16; 3] {
        use sp2_core::engine::gyro::{BIAS_RAD_S, GYRO_FULL_SCALE_DPS, MOUNT};
        let m = MOUNT;
        let c = |r: usize, k: usize| {
            m[(r + 1) % 3][(k + 1) % 3] * m[(r + 2) % 3][(k + 2) % 3]
                - m[(r + 1) % 3][(k + 2) % 3] * m[(r + 2) % 3][(k + 1) % 3]
        };
        let det = m[0][0] * c(0, 0) + m[0][1] * c(0, 1) + m[0][2] * c(0, 2);
        let per_count = f64::from(GYRO_FULL_SCALE_DPS) * sp2_core::kin::DEG / 32768.0;
        core::array::from_fn(|i| {
            let g = (0..3).map(|k| c(k, i) / det * rate[k]).sum::<f64>() + BIAS_RAD_S[i];
            (g / per_count).round() as i16
        })
    }

    /// The plate IMU's lines and a STATUS each tick for `secs`, the plate turning at `rate` about its z; the first tick that trips, with every
    /// tick's one-shot events told as the loop tells them.
    fn gyro_ticks(
        bench: &mut Bench,
        told: &mut Told,
        t: &mut f64,
        secs: f64,
        rate: f64,
    ) -> Option<TickOutput> {
        let q = bench.latest.map_or([0.0; LEGS], |s| s.q_rad);
        let end = *t + secs;
        let mut next_sample = *t;
        while *t < end {
            *t += DT;
            if *t >= next_sample {
                next_sample += 0.005;
                let stamp = (*t % 100.0 * 1e5).floor() * 1e-5;
                let mut gyro = gyro_counts([0.0, 0.0, rate]);
                gyro[0] += i16::from(next_sample * 200.0 % 2.0 < 1.0);
                assert!(
                    bench
                        .imu
                        .push(ImuFeed::Sample {
                            gyro,
                            stamp_s: stamp,
                            rx_link_s: *t,
                        })
                        .is_ok()
                );
            }
            let seq = ((*t * 800.0).round() as u64 % 65536) as u16;
            let out = bench.tick_at(*t, *t, Some(status(seq, BoardState::On, *t, q)));
            told.push_new(&out, &mut bench.ch.event_tx);
            if out.tripped.is_some() {
                return Some(out);
            }
        }
        None
    }

    #[test]
    fn a_plate_that_turns_on_standing_cranks_stops_the_board_and_the_trip_is_told() {
        use sp2_core::engine::gyro::{GYRO_FULL_SCALE_DPS, THRESHOLD_DEG, WINDOW_S};
        let ik = symmetric_ik();
        let q0 = ik.solve(&ZERO_POSE, None, None).unwrap();
        let mut bench = Bench::new(ControlEngine::new(ik, None, 800.0, 200e-6, 1.0, 4096));
        let mut t = 0.0;
        bench.bring_on(q0, &mut t);
        assert!(
            bench
                .imu
                .push(ImuFeed::GyroRange {
                    dps: GYRO_FULL_SCALE_DPS
                })
                .is_ok()
        );
        let mut told = Told::default();
        assert!(gyro_ticks(&mut bench, &mut told, &mut t, WINDOW_S + 0.7, 0.0).is_none());
        let turning = 2.0 * THRESHOLD_DEG * sp2_core::kin::DEG / WINDOW_S;
        let out = gyro_ticks(&mut bench, &mut told, &mut t, WINDOW_S, turning)
            .expect("a plate turning 2 thresholds a window did not trip the loop");
        assert!(out.power_stop);
        assert_eq!(bench.stop, Some(StopCause::Trip));
        let tripped: Vec<_> = bench
            .replies()
            .into_iter()
            .filter_map(|e| match e {
                RtEvent::Trip(g @ GuardTrip::GyroResidual { .. }) => Some(g),
                _ => None,
            })
            .collect();
        assert_eq!(tripped.len(), 1, "the trip is told once: {tripped:?}");
        let IpcEvent::Trip { reason } = RtEvent::Trip(tripped[0]).into_ipc() else {
            panic!("a trip is not told as a trip");
        };
        assert!(reason.contains("deg over"), "{reason}");
    }

    #[test]
    fn recovery_lease_rejects_expired_and_overlong_deadlines() {
        assert!(valid_recovery_lease(0.0, 0.30));
        assert!(!valid_recovery_lease(0.0, 0.300_001));
        assert!(!valid_recovery_lease(1.0, 1.0));
        assert!(!valid_recovery_lease(f64::NAN, 0.1));
    }

    #[test]
    fn a_recovery_plan_starts_only_with_its_live_authorization_and_expires_without_the_host() {
        let ik = symmetric_ik();
        let q = ik.solve(&ZERO_POSE, None, None).unwrap();
        let mut bench = Bench::new(ControlEngine::new(ik, None, 800.0, 200e-6, 1.0, 4096));
        let mut t = 0.0;
        bench.bring_on(q, &mut t);
        bench.load_plan(41, true);
        bench.cmd(42, EngineCmd::StartTrajectory { start_t: 0.0 });
        bench.action(
            43,
            RtAction::StartRecovery {
                traj_id: 7,
                expires_at: t + 0.03,
            },
        );
        bench.action(
            44,
            RtAction::StartRecovery {
                traj_id: 41,
                expires_at: t,
            },
        );
        t += DT;
        bench.tick(t, Some(status(4, BoardState::On, t, q)));
        assert_eq!(bench.engine.mode.kind(), ModeKind::Hold);
        let replies = bench.replies();
        assert!(
            replies.iter().any(|event| matches!(
                event,
                RtEvent::TrajReply {
                    id: 41,
                    ok: true,
                    ..
                }
            )),
            "{replies:?}"
        );
        for id in [42, 43, 44] {
            assert!(replies.iter().any(
                |event| matches!(event, RtEvent::CmdReply { id: got, ok: false, .. } if *got == id)
            ));
        }

        let expires_at = t + 8.0 * DT;
        bench.action(
            45,
            RtAction::StartRecovery {
                traj_id: 41,
                expires_at,
            },
        );
        t += DT;
        let out = bench.tick_at(t, t, Some(status(5, BoardState::On, t, q)));
        let replies = bench.replies();
        assert!(
            running_trajectory(&bench.engine, 41),
            "{replies:?}; state {:?}, trip {:?}, abandonment {:?}; recovery {:?}",
            out.state,
            out.tripped,
            out.abandoned,
            bench.flags.recovery
        );

        // A renewal for another ID cannot extend this authorization. A renewal that
        // entered the queue before expiry but was not applied cannot revive it either.
        bench.action(
            46,
            RtAction::RenewRecovery {
                traj_id: 99,
                expires_at: t + 0.1,
            },
        );
        bench.cmd(
            48,
            EngineCmd::SetPoseTarget {
                pose: ZERO_POSE,
                expires_at: t + 0.1,
            },
        );
        let renewed = expires_at + 4.0 * DT;
        bench.action(
            49,
            RtAction::RenewRecovery {
                traj_id: 41,
                expires_at: renewed,
            },
        );
        t += DT;
        bench.tick(t, Some(status(6, BoardState::On, t, q)));
        assert!(running_trajectory(&bench.engine, 41));
        let replies = bench.replies();
        for (id, ok) in [(46, false), (48, false), (49, true)] {
            assert!(replies.iter().any(|event| matches!(event, RtEvent::CmdReply { id: got, ok: result, .. } if *got == id && *result == ok)), "{replies:?}");
        }
        bench.action(
            47,
            RtAction::RenewRecovery {
                traj_id: 41,
                expires_at: t + 0.1,
            },
        );
        let out = bench.tick_at(
            renewed,
            renewed,
            Some(status(7, BoardState::On, renewed, q)),
        );
        assert_eq!(out.mode_kind, ModeKind::Hold);
        assert!(out.power_stop);
        assert!(
            out.send_q.is_none(),
            "expiry must not send a replacement target before STOP"
        );
        assert_eq!(bench.stop, Some(StopCause::Recovery));
        let abandoned = out
            .abandoned
            .expect("expiry abandons the exact recovery trajectory");
        assert_eq!(abandoned.cause, Abandon::RecoveryEvidenceExpired);
        assert_eq!(abandoned.traj_id, Some(41));
        assert!(bench.replies().iter().any(|event| matches!(
            event,
            RtEvent::CmdReply {
                id: 47,
                ok: false,
                ..
            }
        )));
        bench.action(
            50,
            RtAction::RenewRecovery {
                traj_id: 41,
                expires_at: renewed + 0.1,
            },
        );
        let next = bench.tick_at(
            renewed + DT,
            renewed + DT,
            Some(status(8, BoardState::On, renewed + DT, q)),
        );
        assert!(!running_trajectory(&bench.engine, 41));
        assert!(next.send_q.is_none());
    }

    #[test]
    fn hold_during_recovery_stops_the_board_without_a_target() {
        let ik = symmetric_ik();
        let q = ik.solve(&ZERO_POSE, None, None).unwrap();
        let mut bench = Bench::new(ControlEngine::new(ik, None, 800.0, 200e-6, 1.0, 4096));
        let mut t = 0.0;
        bench.bring_on(q, &mut t);
        bench.load_plan(41, true);
        bench.action(
            42,
            RtAction::StartRecovery {
                traj_id: 41,
                expires_at: t + 0.1,
            },
        );
        t += DT;
        bench.tick(t, Some(status(4, BoardState::On, t, q)));
        assert!(running_trajectory(&bench.engine, 41));
        bench.cmd(43, EngineCmd::Hold);
        t += DT;
        let out = bench.tick_at(t, t, Some(status(5, BoardState::On, t, q)));
        assert!(out.power_stop && out.send_q.is_none());
        assert_eq!(bench.stop, Some(StopCause::Recovery));
        bench.action(
            44,
            RtAction::StartRecovery {
                traj_id: 41,
                expires_at: t + 0.1,
            },
        );
        t += DT;
        let out = bench.tick_at(t, t, Some(status(6, BoardState::On, t, q)));
        assert!(!running_trajectory(&bench.engine, 41));
        assert!(out.send_q.is_none());
    }

    #[test]
    fn a_recovery_plan_cannot_start_in_the_same_batch_as_a_stop_or_after_it() {
        for stop in [StopCause::Operator, StopCause::ClientEof] {
            let ik = symmetric_ik();
            let q = ik.solve(&ZERO_POSE, None, None).unwrap();
            let mut bench = Bench::new(ControlEngine::new(ik, None, 800.0, 200e-6, 1.0, 4096));
            let mut t = 0.0;
            bench.bring_on(q, &mut t);
            bench.load_plan(41, true);
            t += DT;
            bench.tick(t, Some(status(4, BoardState::On, t, q)));
            assert!(bench.replies().iter().any(|event| matches!(
                event,
                RtEvent::TrajReply {
                    id: 41,
                    ok: true,
                    ..
                }
            )));
            bench.estop.store(stop as u64, Ordering::Release);
            for seq in [5, 6] {
                bench.action(
                    50,
                    RtAction::StartRecovery {
                        traj_id: 41,
                        expires_at: t + 0.1,
                    },
                );
                t += DT;
                let out = bench.tick_at(t, t, Some(status(seq, BoardState::On, t, q)));
                assert_eq!(out.mode_kind, ModeKind::Hold);
                assert!(bench.replies().iter().any(|event| matches!(
                    event,
                    RtEvent::CmdReply {
                        id: 50,
                        ok: false,
                        ..
                    }
                )));
            }
        }
    }

    #[test]
    fn a_recovery_plan_that_reaches_its_end_holds_during_the_hosts_settling_check() {
        let ik = symmetric_ik();
        let q = ik.solve(&ZERO_POSE, None, None).unwrap();
        let mut bench = Bench::new(ControlEngine::new(ik, None, 800.0, 200e-6, 1.0, 4096));
        let mut t = 0.0;
        bench.bring_on(q, &mut t);
        bench.load_plan(41, true);
        bench.action(
            42,
            RtAction::StartRecovery {
                traj_id: 41,
                expires_at: t + 0.12,
            },
        );
        for seq in 4..72 {
            t += DT;
            bench.tick(t, Some(status(seq, BoardState::On, t, q)));
        }
        assert!(bench.flags.recovery.is_some_and(|plan| plan.completed));
        assert_eq!(bench.engine.mode.kind(), ModeKind::Hold);
        bench.action(
            43,
            RtAction::RenewRecovery {
                traj_id: 41,
                expires_at: t + 0.12,
            },
        );
        bench.action(
            44,
            RtAction::StartRecovery {
                traj_id: 41,
                expires_at: t + 0.12,
            },
        );
        t += DT;
        let out = bench.tick_at(t, t, Some(status(72, BoardState::On, t, q)));
        assert_eq!(out.mode_kind, ModeKind::Hold);
        let replies = bench.replies();
        assert!(replies.iter().any(|e| matches!(
            e,
            RtEvent::CmdReply {
                id: 43,
                ok: true,
                ..
            }
        )));
        assert!(replies.iter().any(|e| matches!(
            e,
            RtEvent::CmdReply {
                id: 44,
                ok: false,
                ..
            }
        )));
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

    /// A tick as `run_rt_thread` runs it (`control_step`) with the plant's clock moved by `d_link` and the tag by `d_t`; the replies to a
    /// trajectory load and start drained on it. The two clocks are not the same number, so a call site that hands the engine one for
    /// the other changes the answer.
    fn start_on_a_tick_that_moves(d_t: f64, d_link: f64) -> (Vec<RtEvent>, bool) {
        let ik = symmetric_ik();
        let q0 = ik.solve(&ZERO_POSE, None, None).unwrap();
        let mut bench = Bench::new(ControlEngine::new(ik, None, 800.0, 200e-6, 1.0, 4096));
        let mut t = 0.0;
        bench.bring_on(q0, &mut t);
        let mut link = t;
        t += DT;
        link += DT;
        bench.load(42);
        let _ = bench.tick_at(t, link, Some(status(10, BoardState::On, link, q0)));
        let _ = bench.replies();
        bench.load(8);
        bench.cmd(7, EngineCmd::StartTrajectory { start_t: 0.0 });
        let _ = bench.tick_at(t + d_t, link + d_link, None);
        let running = matches!(bench.engine.mode, ControlMode::Trajectory { .. });
        (bench.replies(), running)
    }

    /// The host-stall check (FW_USB_QUIET_S) runs on link time: the board's watchdog counts the plant's clock. A jump of 0.3 s in link
    /// time alone is a stall, so the load and the start drained with it are refused.
    #[test]
    fn a_jump_in_link_time_alone_is_a_host_stall() {
        let (replies, running) = start_on_a_tick_that_moves(DT, 0.3);
        assert!(
            matches!(
                replies.as_slice(),
                [
                    RtEvent::TrajReply {
                        id: 8,
                        ok: false,
                        busy: false,
                        not_driving: true,
                        ..
                    },
                    RtEvent::CmdReply {
                        id: 7,
                        ok: false,
                        ..
                    }
                ]
            ),
            "a 0.3 s gap in link time was not a stall: {replies:?}"
        );
        assert!(!running);
    }

    /// And the tag does not decide it: a jump of 0.3 s in protocol time alone is not a stall, the load and the start are applied.
    #[test]
    fn a_jump_in_protocol_time_alone_is_not_a_host_stall() {
        let (replies, running) = start_on_a_tick_that_moves(0.3, DT);
        assert!(
            matches!(
                replies.as_slice(),
                [
                    RtEvent::TrajReply {
                        id: 8,
                        ok: true,
                        ..
                    },
                    RtEvent::CmdReply {
                        id: 7,
                        ok: true,
                        ..
                    }
                ]
            ),
            "a 0.3 s gap in the tag was a stall: {replies:?}"
        );
        assert!(running);
    }

    /// The loop as the daemon runs it (`run_rt_thread`), its link clock a file the test writes: a jump of the file's segment moves link time
    /// by 10 s while the wall clock keeps its pace. Only the loop's own hand-off of its two clocks to `control_step` can tell the host stall
    /// it is (the stall check judges link time) from a tag that merely moved. A trajectory runs; then link time jumps; the loop must
    /// abandon the motion with no trip: a stall that was missed leaves the trajectory running, and a link time taken for the tag
    /// moves the trajectory 10 s on and trips the jump guard.
    #[test]
    fn the_loop_judges_a_host_stall_on_the_link_clock_it_reads() {
        use std::os::unix::fs::FileExt;
        use std::time::Instant;

        use crate::link_clock::{LinkClock, monotonic_s};
        use sp2_core::engine::ModeKind;

        // The host's file: the segment [version, link0, wall0, scale] and no progress; link time = monotonic - wall0 + link0.
        let wall0 = monotonic_s();
        let mut bytes = Vec::new();
        for v in [1.0, 0.0, wall0, 1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0] {
            bytes.extend_from_slice(&f64::to_ne_bytes(v));
        }
        let path = std::env::temp_dir().join(format!("sp2-rt-loop-clock-{}", std::process::id()));
        std::fs::write(&path, &bytes).unwrap();
        let file = std::fs::OpenOptions::new().write(true).open(&path).unwrap();
        let link = LinkTime::new(Instant::now(), Some(LinkClock::open(&path).unwrap()));

        let ik = symmetric_ik();
        let q0 = ik.solve(&ZERO_POSE, None, None).unwrap();
        let Bench {
            engine,
            ch,
            serial,
            mut cmds,
            mut trajs,
            _far_ends: (_serial_out, _recycled, telem, _tape),
            ..
        } = Bench::new(ControlEngine::new(ik, None, 800.0, 200e-6, 1.0, 4096));
        let shutdown = Arc::new(AtomicBool::new(false));
        let handle = {
            let shutdown = Arc::clone(&shutdown);
            thread::spawn(move || {
                run_rt_thread(
                    engine,
                    link,
                    shutdown,
                    Arc::new(AtomicU64::new(0)),
                    Arc::new(AtomicU64::new(0)),
                    ch,
                );
            })
        };

        // What the test pushes is stamped with the plant's clock, as the board stamps its STATUS.
        struct Run {
            serial: Producer<SerialToRt>,
            telem: Consumer<TelemetrySnapshot>,
            q: [f64; LEGS],
            wall0: f64,
            jumped: f64,
            seq: u16,
            last: Option<TelemetrySnapshot>,
            worst_trips: u64,
        }
        impl Run {
            fn feed(&mut self, board: BoardState) {
                let t = monotonic_s() - self.wall0 + self.jumped;
                let _ = self.serial.push(SerialToRt {
                    link_up: true,
                    status: Some(status(self.seq, board, t, self.q)),
                    held: false,
                });
                self.seq += 1;
            }

            /// Feeds a status every 5 ms and reads telemetry until `done` holds on the newest snapshot, for at most 3 s.
            fn until(&mut self, done: impl Fn(&TelemetrySnapshot) -> bool) -> bool {
                let end = Instant::now() + Duration::from_secs(3);
                while Instant::now() < end {
                    self.feed(BoardState::On);
                    while let Ok(snap) = self.telem.pop() {
                        self.worst_trips = self.worst_trips.max(snap.trips);
                        self.last = Some(snap);
                    }
                    if self.last.as_ref().is_some_and(&done) {
                        return true;
                    }
                    thread::sleep(Duration::from_millis(5));
                }
                false
            }
        }
        let mut run = Run {
            serial,
            telem,
            q: q0,
            wall0,
            jumped: 0.0,
            seq: 0,
            last: None,
            worst_trips: 0,
        };

        run.feed(BoardState::Off);
        run.feed(BoardState::Off);
        assert!(
            run.until(|s| s.state == MachineState::On),
            "the loop never reached On"
        );
        // A trajectory of 60 s (800 samples 75 ms apart: z 0 to 4 mm), far longer than the test's waits, so only a stall can end it.
        let poses = (0..800)
            .map(|k| [0.0, 0.0, 0.005 * (k as f64), 0.0, 0.0, 0.0])
            .collect();
        assert!(
            trajs
                .push(StagedTrajectory::new(1, 1, 0.075, poses, false))
                .is_ok()
        );
        assert!(
            cmds.push(RtCommand {
                ipc_id: Some(2),
                action: RtAction::Engine(EngineCmd::StartTrajectory { start_t: 0.0 }),
            })
            .is_ok()
        );
        assert!(
            run.until(|s| s.mode_kind == ModeKind::Trajectory),
            "the trajectory never started"
        );
        // It keeps running while the clocks agree.
        thread::sleep(Duration::from_millis(200));
        assert!(
            run.until(|s| s.mode_kind == ModeKind::Trajectory),
            "the trajectory ended without a jump"
        );
        assert_eq!(run.worst_trips, 0, "a trip before the jump");

        // Link time jumps 10 s; the wall clock does not.
        run.jumped = 10.0;
        file.write_all_at(&f64::to_ne_bytes(run.jumped), 8).unwrap();
        let abandoned = run.until(|s| s.mode_kind != ModeKind::Trajectory);
        let state = run.last.as_ref().map(|s| s.state);
        shutdown.store(true, Ordering::Relaxed);
        handle.join().unwrap();
        std::fs::remove_file(&path).unwrap();
        assert!(
            abandoned,
            "a 10 s jump of link time did not stop the trajectory: the loop judged the host stall on the wrong clock"
        );
        assert_eq!(
            run.worst_trips, 0,
            "the loop tripped on the jump: it took link time for the tag"
        );
        assert_eq!(state, Some(MachineState::On));
    }

    /// SC3 (#1199): a host-silence hold the board reports abandons the trajectory under way, and no start or load is taken while it
    /// lasts; once the board no longer holds (a MOTION ended it), a fresh load and start run.
    #[test]
    fn a_board_hold_abandons_the_motion_and_refuses_a_start_until_it_ends() {
        let ik = symmetric_ik();
        let q0 = ik.solve(&ZERO_POSE, None, None).unwrap();
        let mut bench = Bench::new(ControlEngine::new(ik, None, 800.0, 200e-6, 1.0, 4096));
        let mut t = 0.0;
        bench.bring_on(q0, &mut t);
        t += DT;
        bench.load(1);
        bench.cmd(2, EngineCmd::StartTrajectory { start_t: 0.0 });
        bench.tick(t, Some(status(10, BoardState::On, t, q0)));
        let _ = bench.replies();
        assert!(matches!(bench.engine.mode, ControlMode::Trajectory { .. }));

        // The board reports a hold: the trajectory is abandoned, and a load and a start drained while it lasts are refused.
        t += DT;
        bench.tick_held(t, Some(status(11, BoardState::On, t, q0)), true);
        assert!(!matches!(bench.engine.mode, ControlMode::Trajectory { .. }));
        t += DT;
        bench.load(3);
        bench.cmd(4, EngineCmd::StartTrajectory { start_t: 0.0 });
        bench.tick_held(t, Some(status(12, BoardState::On, t, q0)), true);
        assert!(matches!(
            bench.replies().as_slice(),
            [
                RtEvent::TrajReply {
                    id: 3,
                    ok: false,
                    ..
                },
                RtEvent::CmdReply {
                    id: 4,
                    ok: false,
                    ..
                }
            ]
        ));
        assert!(!matches!(bench.engine.mode, ControlMode::Trajectory { .. }));
        assert_eq!(bench.engine.state, MachineState::On);

        // The hold ended (a MOTION): a fresh load and start run.
        t += DT;
        bench.load(5);
        bench.cmd(6, EngineCmd::StartTrajectory { start_t: 0.0 });
        bench.tick(t, Some(status(13, BoardState::On, t, q0)));
        assert!(matches!(
            bench.replies().as_slice(),
            [
                RtEvent::TrajReply {
                    id: 5,
                    ok: true,
                    ..
                },
                RtEvent::CmdReply {
                    id: 6,
                    ok: true,
                    ..
                }
            ]
        ));
        assert!(matches!(bench.engine.mode, ControlMode::Trajectory { .. }));
    }

    /// #1303: the stop a tick decides on the IPC thread's flag is told with the flag's cause (a client's Stop, a client gone), and a
    /// tick with no flag and no trip decides none.
    #[test]
    fn a_stop_raised_by_the_ipc_thread_is_decided_with_its_cause() {
        let ik = symmetric_ik();
        let q0 = ik.solve(&ZERO_POSE, None, None).unwrap();
        let mut bench = Bench::new(ControlEngine::new(ik, None, 800.0, 200e-6, 1.0, 4096));
        let mut t = 1.0;
        bench.tick(t, Some(status(1, BoardState::Off, t, q0)));
        assert_eq!(bench.stop, None);
        for (k, cause) in [StopCause::Operator, StopCause::ClientEof]
            .into_iter()
            .enumerate()
        {
            cause.raise_on(&bench.estop);
            t += DT;
            bench.tick(t, Some(status(2 + k as u16, BoardState::Off, t, q0)));
            assert_eq!(bench.stop, Some(cause));
        }
        t += DT;
        bench.tick(t, Some(status(9, BoardState::Off, t, q0)));
        assert_eq!(bench.stop, None, "the flag is taken once");
    }

    #[test]
    fn confirmed_stop_keeps_token_and_sends_no_replacement_target() {
        let ik = symmetric_ik();
        let q0 = ik.solve(&ZERO_POSE, None, None).unwrap();
        let mut bench = Bench::new(ControlEngine::new(ik, None, 800.0, 200e-6, 1.0, 4096));
        let mut t = 0.0;
        bench.bring_on(q0, &mut t);
        let signal = StopSignal {
            cause: StopCause::Operator,
            token: 42,
        };
        assert!(signal.raise_on(&bench.estop));
        t += DT;
        let (out, stop) = control_step(
            &mut bench.engine,
            &mut bench.ch,
            &mut bench.flags,
            &mut bench.latest,
            &bench.estop,
            StepTimes {
                tag: t,
                link: t,
                mono: t,
            },
        );
        assert!(out.power_stop);
        assert!(out.send_q.is_none());
        assert_eq!(stop, Some(signal));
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
                        held: false,
                    })
                    .is_ok()
            );
        }
        let (out, stop) = control_step(
            &mut bench.engine,
            &mut bench.ch,
            &mut bench.flags,
            &mut bench.latest,
            &bench.estop,
            StepTimes {
                tag: b,
                link: b,
                mono: b,
            },
        );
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
        assert_eq!(
            stop.map(|signal| signal.cause),
            Some(StopCause::Trip),
            "a stop the engine decided on its own trip is told as a trip"
        );
    }

    const A_LIM: f64 = sp2_core::safety::A_LIM;
    const PERIOD: f64 = 1.0 / 800.0;

    /// A TARGET as the G474 reads it: the frame the daemon's serial writer sends, decoded.
    fn on_the_wire(tag_s: f64, q: [f64; LEGS]) -> (f64, [f64; LEGS]) {
        let frame =
            sp2_core::wire::encode(&sp2_core::wire::WireMsg::Target(sp2_core::wire::Target {
                tag_s,
                q,
            }))
            .unwrap();
        match sp2_core::wire::decode(&frame[..frame.len() - 1]).unwrap() {
            sp2_core::wire::WireMsg::Target(t) => (t.tag_s, t.q),
            other => panic!("not a TARGET: {other:?}"),
        }
    }

    /// The board's reading of a minimum-jerk crank move planned at A_PLAN (host/safety/accel.py `guard_readings`, its arithmetic):
    /// tag times from the frames, angles carried as the f32 the frame holds; deg/s^2, the peak over the move.
    fn move_peak(ticks: &[(f64, f64)]) -> f64 {
        const A_PLAN: f64 = 4943.0; // host/safety/accel.py A_PLAN
        let d = 12.44_f64.to_radians();
        let dur = (10.0 / 3.0_f64.sqrt() * 12.44 / A_PLAN).sqrt();
        let first = ticks[0].1;
        let read: Vec<(f64, f64)> = ticks
            .iter()
            .map(|&(tag, at)| {
                let u = ((at - first) / dur).clamp(0.0, 1.0);
                let q = d * (10.0 * u.powi(3) - 15.0 * u.powi(4) + 6.0 * u.powi(5));
                let (tag, q) = on_the_wire(tag, [q; LEGS]);
                (tag, q[0].to_degrees())
            })
            .collect();
        let v: Vec<f64> = read
            .windows(2)
            .map(|w| (w[1].1 - w[0].1) / (w[1].0 - w[0].0))
            .collect();
        let dt: Vec<f64> = read.windows(2).map(|w| w[1].0 - w[0].0).collect();
        (1..v.len())
            .map(|k| (v[k] - v[k - 1]).abs() / ((dt[k] + dt[k - 1]) / 2.0))
            .fold(0.0, f64::max)
    }

    /// #1433, the twin of tests/test_realrun_tick_time.py: the loop computes a tick's pose at the time the TARGET's tag will carry
    /// (the wire rounds a tag to whole us), so the board's second difference reads the plan, not the plan plus the rounding.
    /// The same replay: 100 schedules 10 us late on average; at the tag's time every one reads under A_LIM (host/safety/accel.py,
    /// 5000 deg/s^2), at the unrounded wall time (the loop before the fix) the same schedules read over it.
    #[test]
    fn a_ticks_time_is_its_targets_tag_so_the_board_reads_the_pose_at_the_time_it_was_computed_for()
    {
        let mut seed: u64 = 1433;
        let mut uniform = move || {
            seed = seed
                .wrapping_mul(6364136223846793005)
                .wrapping_add(1442695040888963407);
            ((seed >> 11) as f64 + 0.5) / (1u64 << 53) as f64
        };
        let (mut at_tick, mut at_wall) = (0.0_f64, 0.0_f64);
        for _ in 0..100 {
            let start = 30.0 + uniform() * 1e-3;
            let mut next_t = start;
            let (mut tick_pairs, mut wall_pairs) = (Vec::new(), Vec::new());
            for _ in 0..120 {
                let wall = next_t - 10e-6 * uniform().ln(); // woke an exponential lateness after it was due
                let times = tick_times(wall, next_t, PERIOD, false);
                next_t = times.next_t;
                // The tick's own time is the tag's: the frame carries it back unchanged.
                assert_eq!(
                    on_the_wire(times.now, [0.0; LEGS]).0,
                    times.now,
                    "wall {wall}"
                );
                tick_pairs.push((times.now, times.now));
                wall_pairs.push((times.now, wall));
            }
            at_tick = at_tick.max(move_peak(&tick_pairs));
            at_wall = at_wall.max(move_peak(&wall_pairs));
        }
        assert!(at_tick < A_LIM, "read at the tick's time: {at_tick}");
        assert!(
            at_wall > A_LIM,
            "the measure sees the unrounded time: {at_wall}"
        );
    }

    /// max-physical-lab/stewart-platform-2-0#1463: a tick that wakes just under one period late must not leave the next tick due almost at
    /// once. Two TARGET tags a few us apart make the board's second difference read the f32 quantization of q as acceleration (5117 deg/s^2 at
    /// 3 us on a move held to A_PLAN). One tick k is made late by PERIOD - g, every other wakes 2 us after it is due; whichever tick it is,
    /// the move reads under A_LIM at every gap.
    #[test]
    fn a_tick_almost_a_period_late_leaves_no_two_tags_a_few_us_apart() {
        for gap_us in [3.0, 5.0, 7.0, 12.0] {
            let mut worst = 0.0_f64;
            for k in 1..100 {
                let mut next_t = 30.0;
                let mut pairs = Vec::new();
                for i in 0..120 {
                    let late = if i == k { PERIOD - gap_us * 1e-6 } else { 2e-6 };
                    let times = tick_times(next_t + late, next_t, PERIOD, false);
                    next_t = times.next_t;
                    pairs.push((times.now, times.now));
                }
                worst = worst.max(move_peak(&pairs));
            }
            assert!(worst < A_LIM, "gap {gap_us} us: the move reads {worst}");
        }
    }

    /// max-physical-lab/stewart-platform-2-0#1485: the loop waits for a link time, so at scale 0.25 a link millisecond takes four wall ones, and
    /// a tick's tag is the link time it woke at.
    #[test]
    fn the_loop_paces_on_link_time_at_the_scale_the_clock_file_runs() {
        let path = std::env::temp_dir().join(format!("sp2-rt-pace-{}", std::process::id()));
        let wall0 = crate::link_clock::monotonic_s() - 2.0;
        // (link time 10 s at 2 s of the file's wall, at scale 0.25: ~10.5 s now)
        let bytes = crate::link_clock::file_bytes([1.0, 10.0, wall0, 0.25], [0.0; 4]);
        std::fs::write(&path, bytes).unwrap();
        let mut link = LinkTime::new(
            std::time::Instant::now(),
            Some(crate::link_clock::LinkClock::open(&path).unwrap()),
        );
        let shutdown = AtomicBool::new(false);
        let due = link.tick_s() + 0.02; // 20 link ms: 80 wall ms at 0.25
        let started = std::time::Instant::now();
        sleep_until(&mut link, due, &shutdown);
        let waited = started.elapsed().as_secs_f64();
        let tick = tick_times(link.tick_s(), due, PERIOD, false);
        std::fs::remove_file(&path).unwrap();
        assert!(
            (0.07..0.2).contains(&waited),
            "waited {waited} wall s for 20 link ms at scale 0.25"
        );
        assert!(
            (tick.now - 10.52).abs() < 0.05,
            "the tag {} is link time",
            tick.now
        );
    }

    /// max-physical-lab/stewart-platform-2-0#1485: before the first good read of the clock file the loop's time is the daemon's wall clock, and
    /// the file's link time can then be behind it (the emulator a little ahead of the wait) or far ahead: either way the tick it is read at
    /// has no lateness and the next is due a period on from it (no jitter of (link - wall) / scale, no sleep of the difference).
    fn a_clock_resumes_after_a_carried_time(case: &str, link_at_read: f64) {
        use crate::link_clock::{LinkClock, file_bytes, monotonic_s};
        let path =
            std::env::temp_dir().join(format!("sp2-rt-resume-{}-{case}", std::process::id()));
        std::fs::write(&path, file_bytes([1.0, 0.0, monotonic_s(), 1.0], [0.0; 4])).unwrap();
        let mut link = LinkTime::new(
            std::time::Instant::now(),
            Some(LinkClock::open(&path).unwrap()),
        );
        // the file is cut short (a write the host has not finished): reads fail
        std::fs::OpenOptions::new()
            .write(true)
            .open(&path)
            .unwrap()
            .set_len(0)
            .unwrap();
        let (start, raw) = link.tick_pair();
        assert!(raw.is_nan(), "{case}: the short file was read");
        let mut next_t = start + PERIOD;
        let mut last = (start, false);
        thread::sleep(Duration::from_millis(30));
        let (t1, raw) = link.tick_pair();
        assert!(raw.is_nan() && t1 > start);
        // while the file cannot be read the loop is on its own time: a late tick is a late tick
        assert!(!clock_resumed(last, (t1, false)), "{case}: carried time on");
        let times = tick_times(t1, next_t, PERIOD, false);
        next_t = times.next_t;
        last = (t1, false);
        // the host's file is whole: the link time it says is `link_at_read`
        let wall0 = monotonic_s() - link_at_read;
        std::fs::write(&path, file_bytes([1.0, 0.0, wall0, 1.0], [0.0; 4])).unwrap();
        let (read, raw) = link.tick_pair();
        std::fs::remove_file(&path).unwrap();
        assert_eq!(read, raw, "{case}: the file was not read");
        let resumed = clock_resumed(last, (read, true));
        assert!(
            resumed,
            "{case}: the first good read after a carried time ({t1} -> {read}) is a resumed clock"
        );
        let times = tick_times(read, next_t, PERIOD, resumed);
        assert_eq!(
            times.late_s, 0.0,
            "{case}: a lateness of {} s",
            times.late_s
        );
        assert!(!times.behind, "{case}: counted an overrun");
        assert_eq!(
            times.next_t,
            read + PERIOD,
            "{case}: the next tick is due a period on"
        );
    }

    /// The file's link time is behind the time carried on the wall (the emulator a little ahead of the wait).
    #[test]
    fn a_clock_that_resumes_behind_the_carried_time_is_not_a_late_tick() {
        a_clock_resumes_after_a_carried_time("behind", 0.001);
    }

    /// The file's link time is far ahead of the time carried on the wall.
    #[test]
    fn a_clock_that_resumes_ahead_of_the_carried_time_is_not_a_late_tick() {
        a_clock_resumes_after_a_carried_time("ahead", 40.0);
    }

    /// max-physical-lab/stewart-platform-2-0#1485: the loop as the daemon runs it (`run_rt_thread`) at the scale 0.25 the emulator runs at, link
    /// time (~100 s) far from the daemon's wall clock (a few s): the TARGETs it writes to the board are tagged on link time, 1 / rate link s
    /// apart. A loop that tags on the wall clock (the tag and the engine's time back to wall, the pacing on link) writes tags the board's
    /// clock fit reads as a wrong offset; the A/B only sees that part of the time.
    #[test]
    fn the_loop_writes_its_targets_tagged_on_link_time_at_the_scale_the_clock_file_runs() {
        use std::time::Instant;

        use crate::link_clock::{LinkClock, file_bytes, monotonic_s};

        const LINK0: f64 = 100.0;
        const SCALE: f64 = 0.25;
        let wall0 = monotonic_s();
        let path = std::env::temp_dir().join(format!("sp2-rt-tags-{}", std::process::id()));
        std::fs::write(&path, file_bytes([1.0, LINK0, wall0, SCALE], [0.0; 4])).unwrap();
        let link = LinkTime::new(Instant::now(), Some(LinkClock::open(&path).unwrap()));
        let ik = symmetric_ik();
        let q0 = ik.solve(&ZERO_POSE, None, None).unwrap();
        let Bench {
            engine,
            ch,
            mut serial,
            _far_ends: (mut serial_out, _recycled, _telem, _tape),
            ..
        } = Bench::new(ControlEngine::new(ik, None, 800.0, 200e-6, 1.0, 4096));
        let shutdown = Arc::new(AtomicBool::new(false));
        let handle = {
            let shutdown = Arc::clone(&shutdown);
            thread::spawn(move || {
                run_rt_thread(
                    engine,
                    link,
                    shutdown,
                    Arc::new(AtomicU64::new(0)),
                    Arc::new(AtomicU64::new(0)),
                    ch,
                );
            })
        };
        // The plant's clock is link time; the board answers every 5 wall ms: Off twice, then On.
        let mut tags = Vec::new();
        let mut seq = 0u16;
        let end = Instant::now() + Duration::from_millis(1500);
        while Instant::now() < end && tags.len() < 120 {
            let link_t = LINK0 + (monotonic_s() - wall0) * SCALE;
            let board = if seq < 2 {
                BoardState::Off
            } else {
                BoardState::On
            };
            let _ = serial.push(SerialToRt {
                link_up: true,
                status: Some(status(seq, board, link_t, q0)),
                held: false,
            });
            seq = seq.saturating_add(1);
            while let Ok(msg) = serial_out.pop() {
                if let RtToSerial::Target { tag_s, .. } = msg {
                    tags.push(tag_s);
                }
            }
            thread::sleep(Duration::from_millis(5));
        }
        shutdown.store(true, Ordering::Relaxed);
        handle.join().unwrap();
        std::fs::remove_file(&path).unwrap();
        assert!(tags.len() >= 40, "only {} TARGETs written", tags.len());
        assert!(
            tags.iter().all(|t| (LINK0..LINK0 + 1.0).contains(t)),
            "a tag is not on link time (~{LINK0} s): {:?}",
            &tags[..tags.len().min(8)]
        );
        // (the board drops a tag that is not after the last admitted one, `fw_admit.c order_current`: none is written)
        assert!(
            tags.windows(2).all(|w| w[1] > w[0]),
            "a tag is not after the one before it"
        );
        let mut gaps: Vec<f64> = tags.windows(2).map(|w| w[1] - w[0]).collect();
        gaps.sort_by(f64::total_cmp);
        let median = gaps[gaps.len() / 2];
        assert!(
            (median - PERIOD).abs() < 0.1 * PERIOD,
            "the tags are {median} s apart at the median, not 1 / 800 link s"
        );
        // The least spacing of the written tags is the floor the engine declares to its pose filter (`filter_spacing_window`): a loop that
        // paced tighter would break the bound the filter's stops are proved for (a step under the floor is counted in the telemetry,
        // `spacing_violations`; the longest spacing is the host's load, which this test cannot bound).
        let (floor, _) = sp2_core::tag_grid::filter_spacing_window(800.0);
        assert!(
            gaps[0] >= floor,
            "two tags {} s apart, under the {floor} s the filter is declared for",
            gaps[0]
        );
    }

    /// A trajectory started on a tick starts at that tick's own time, whatever the command carried: the clock the tick evaluates it on
    /// (max-physical-lab/stewart-platform-2-0#1485: the IPC thread once stamped it on the wall, the loop on link time).
    #[test]
    fn a_trajectory_starts_at_the_ticks_own_time_not_the_commands() {
        let ik = symmetric_ik();
        let q0 = ik.solve(&ZERO_POSE, None, None).unwrap();
        let mut bench = Bench::new(ControlEngine::new(ik, None, 800.0, 200e-6, 1.0, 4096));
        let mut t = 0.0;
        bench.bring_on(q0, &mut t);
        t += DT;
        bench.load(42);
        bench.tick(t, Some(status(10, BoardState::On, t, q0)));
        let _ = bench.replies();
        bench.cmd(7, EngineCmd::StartTrajectory { start_t: 1.0e9 });
        t += DT;
        bench.tick(t, Some(status(11, BoardState::On, t, q0)));
        match bench.engine.mode {
            ControlMode::Trajectory { start_t, .. } => {
                assert!(
                    (start_t - t).abs() < 1e-6,
                    "started at {start_t}, the tick is at {t}"
                )
            }
            other => panic!("not a trajectory: {other:?}"),
        }
    }

    fn snap() -> TelemetrySnapshot {
        TelemetrySnapshot {
            t_s: 0.0,
            state: MachineState::Disconnected,
            board_state: 0,
            mode_kind: ModeKind::Hold,
            qok: 0,
            flags: 0,
            drives_packed: 0,
            back_byte: 0,
            pose: [0.0; LEGS],
            q_cmd: [0.0; LEGS],
            q_read: [0.0; LEGS],
            theta_s: 0.0,
            jitter_p50_ms: 0.0,
            jitter_p99_ms: 0.0,
            jitter_max_ms: 0.0,
            ticks: 0,
            overruns: 0,
            trips: 0,
            cfg: 0,
            t_read: [0.0; LEGS],
            board_now_s: 0.0,
            board_off_s: 0.0,
            link_s: 0.0,
            spacing_violations: 0,
            relabels: [0; LEGS],
            link: Default::default(),
            crank_shortfalls: 0,
            crank_unverified: 0,
            crank_budget_out: 0,
            abandons: 0,
            resynced: 0,
            tube_exits: 0,
            gyro_resid_deg: 0.0,
            gyro_state: 0,
        }
    }

    /// A snapshot the telemetry ring has no room for is dropped and counted (#1675), never silently: the counter the host is told
    /// with each HEALTH frame is the count of these refusals.
    #[test]
    fn a_snapshot_the_telemetry_ring_has_no_room_for_is_counted() {
        let refused = Arc::new(AtomicU64::new(0));
        let (telem_tx, _telem) = RingBuffer::new(2);
        let mut ch = RtChannels {
            serial_rx: RingBuffer::new(1).1,
            imu_rx: RingBuffer::new(1).1,
            serial_tx: EventTx::new(RingBuffer::new(1).0, Arc::clone(&refused)),
            cmd_rx: RingBuffer::new(1).1,
            traj_rx: RingBuffer::new(1).1,
            traj_recycle_tx: RingBuffer::new(1).0,
            telem_tx,
            tape_tx: RingBuffer::new(1).0,
            tape_dropped: Arc::new(AtomicU64::new(0)),
            telem_dropped: Arc::new(AtomicU64::new(0)),
            tube_overflow: Arc::new(AtomicU64::new(0)),
            link_stats: Arc::new(LinkStats::default()),
            event_tx: EventTx::new(RingBuffer::new(1).0, refused),
        };
        push_telemetry(&mut ch, snap());
        push_telemetry(&mut ch, snap());
        assert_eq!(
            ch.telem_dropped.load(Ordering::Relaxed),
            0,
            "both snapshots fit the ring"
        );
        push_telemetry(&mut ch, snap());
        push_telemetry(&mut ch, snap());
        assert_eq!(
            ch.telem_dropped.load(Ordering::Relaxed),
            2,
            "each refusal past the full ring is counted"
        );
    }

    /// The tube overflow of the last tick is kept where the ipc thread reads it for the host (#1675):
    /// a stream racing ahead of the filter at 10 mm a tick (as tube.rs's own test feeds its chain),
    /// more targets than the chain's 256 rooms — the filter follows at its accel allowance, the
    /// targets it has not reached pile past the chain's room, and the count the last tick reports
    /// is not zero. Deleting the store in `control_step` turns this red.
    #[test]
    fn the_tube_overflow_of_the_last_tick_is_kept_for_the_host() {
        let ik = symmetric_ik();
        let q0 = ik.solve(&ZERO_POSE, None, None).unwrap();
        let mut bench = Bench::new(ControlEngine::new(ik, None, 800.0, 200e-6, 1.0, 4096));
        let mut t = 0.0;
        bench.bring_on(q0, &mut t);
        t += DT;
        let mut out = bench.tick_at(t, t, Some(status(10, BoardState::On, t, q0)));
        for i in 1..=400u32 {
            t += DT;
            let mut pose = ZERO_POSE;
            pose[0] = f64::from(i) * 10.0;
            bench.cmd(
                9000 + u64::from(i),
                EngineCmd::SetPoseTarget {
                    pose,
                    expires_at: t + 0.5,
                },
            );
            out = bench.tick_at(t, t, Some(status((10 + i) as u16, BoardState::On, t, q0)));
        }
        assert!(
            out.tube_overflow > 0,
            "400 targets at 10 mm a tick past a 256-deep chain overflow it, got {}",
            out.tube_overflow
        );
        assert_eq!(
            bench.ch.tube_overflow.load(Ordering::Relaxed),
            out.tube_overflow,
            "the last tick's overflow is the count kept for the host"
        );
    }
}
