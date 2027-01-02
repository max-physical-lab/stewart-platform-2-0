//! The machine this build plays (build.rs): the one seam between the common core and what only one machine has. Its module lies in
//! rtcore/machines/<machine>/core/ and gives the same names on every machine: `Kinematics` (pose to axis angles and back), `Plant` (what
//! else it keeps and watches), `Lash`, `Region` with `HAS_REGION` and `NO_CONE` (what a stream is certified for), `ImuFeed`, the numbers
//! the pose filter and the acceleration budget plan with (`FILTER_GAINS`, `FILTER_A_MAX`, `filter_budget`, `REGION_FLOOR`,
//! `ACCEL_BUDGET`), the speed a stream is held to (`SPEED_MAX`), how far one frame may move an axis (`JUMP_RAD`), how a discarded motion
//! is braked (`brake_durations`), what a path is refused for beside reach (`first_over_limit`, which of `OverLimit`), and how an angle
//! crosses the wire (`wire_rad`, `Unwrap`).

/// What a path asks of an axis beyond what it has (`first_over_limit`).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum OverLimit {
    Speed,
    Acceleration,
}

include!(concat!(env!("OUT_DIR"), "/machine.rs"));
