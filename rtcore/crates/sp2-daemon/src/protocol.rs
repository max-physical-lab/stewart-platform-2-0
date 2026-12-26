//! IPC framing over local Unix domain sockets (`AF_UNIX`). The version is `PROTOCOL`: the daemon answers a ping with
//! `pong <PROTOCOL>`, and the host refuses a daemon that speaks another (host/rtclient/machine.py open).
//!
//! Frame format: `[u32 len_le][u8 kind][payload (len - 1 bytes)]`.
//! - `0x01`: JSON control command (`IpcCommand`)
//! - `0x02`: Binary fast-path `SetPoseTarget` (`6 * f64 pose + f64 ttl_s`, 56 B, plus `f64 exposure_s` for feedback)
//! - `0x81`: Binary `TelemetrySnapshot` (fixed little-endian struct)
//! - `0x82`: Binary `TapeBatch` (packed array of `TapeSample`)
//! - `0x83`: JSON event / RPC reply (`IpcEvent`)

mod events;

pub use events::{DiagReadEvent, FanEvent, FollowDiagEvent, HealthEvent, IpcEvent, MpwrEvent};

mod tape;

pub use tape::{TAPE_SAMPLE_BYTES, TapeSample, decode_fast_target};

mod commands;

pub use commands::{ConeSpec, ConfigPatch, IpcCommand, RtAction, RtCommand, RtEvent};

mod telemetry;

pub use telemetry::{TELEMETRY_BYTES, TelemetrySnapshot, board_state_code, pack_drives};

mod framing;

pub use framing::{FrameReader, write_ipc_frame};

/// The protocol's version. 2 (#1327): the telemetry and the tape carry each drive's encoder read time and the board's STATUS clock (G474 s), so the
/// host's Status means the same on both runners; a v1 daemon's frames are other sizes. 3 (#1495): the
/// telemetry ends with the pose filter's spacing violations. 4 (#1507): the telemetry ends with each leg's
/// whole-turn relabel count (`relabels`), after `spacing_violations`. 5 (#1325): the telemetry ends with the link's counters (`link`, the Python
/// link's `stats`), the pose filter's crank-check counts and the engine's abandoned motions (`abandons`), after `relabels`. 6 (#1540): the
/// telemetry ends with the engine's re-aimed holds (`resynced`), after `abandons`. 7 (#1539): the telemetry ends with the ticks the pose
/// filter stood outside the tube of certified stream targets (`tube_exits`), after `resynced`, and the daemon tells each excursion (`tube_exit`). 8 (#1546): the daemon tells each change of the board's state
/// as its STATUS reports it (`board_state`: the state, the drives and the fault text), which the host logs as the Python link does (`state`).
/// 9 (#1614): every tape tick carries the engine's setpoint. 10: recovery plans require a current camera authorization to start and continue.
/// 11 (#1585): an operator can await the outcome of its own urgent board Stop.
/// 12 (#1543): a trip clears on the first on-tick after an Enable; no command clears it.
/// 13 (#1617): the telemetry ends with the moving-gyro alarm's residual (`gyro_resid_deg`) and state (`gyro_state`), after `tube_exits`.
/// 14 (#1678): every host-held Stop sends `freeze_trim` (FreezeTrim); a daemon without it is refused at the ping, not silently at Stop.
/// 15 (#1888): `resume_motion` names the tilt cone the new motion is certified for (`cone`), if it is.
/// 16 (#1876): the telemetry carries the expired pose streams (`stream_expiries`, after `tube_exits`) and ends with the age of the command the
/// plate is following (`aim_age_ms`), which every tape tick ends with too.
/// 17 (#1860): the telemetry ends with the firmware id the board's latest STATUS reports (`fw`), after `aim_age_ms`.
/// 18 (#2042): a path comes in pieces (`load_trajectory`'s `first` and `of`), and `start_trajectory` names the path it starts.
/// 19 (#1995): the telemetry ends with the trim drops (`trim_drops`), after `fw`.
/// 20 (#2020): a feedback pose carries its exposure in link seconds. Its `aim_age_ms` counts from that exposure.
pub const PROTOCOL: &str = "sp2.rt/20";
pub const MAX_IPC_FRAME: usize = 8 * 1024 * 1024;
pub const KIND_JSON_CMD: u8 = 0x01;
pub const KIND_BIN_POSE: u8 = 0x02;
pub const KIND_BIN_TELEMETRY: u8 = 0x81;
pub const KIND_BIN_TAPE: u8 = 0x82;
pub const KIND_JSON_EVENT: u8 = 0x83;
