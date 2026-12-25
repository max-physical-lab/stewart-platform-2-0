//! One tick of the loop (`super`) as the host gets it: the 800 Hz tape sample and the telemetry snapshot.

use sp2_core::LEGS;
use sp2_core::engine::{ControlEngine, StatusSnapshot, TickOutput};

use crate::link_stats::LinkCounts;
use crate::protocol::{TapeSample, TelemetrySnapshot, board_state_code, pack_drives};

use super::{JitterStats, LinkFlags};

/// When a tick ran, on the two clocks its frames carry.
#[derive(Clone, Copy)]
pub(super) struct Stamps {
    pub wall_s: f64,
    pub link_s: f64,
}

pub(super) fn tape_sample(
    at: Stamps,
    out: &TickOutput,
    status: Option<&StatusSnapshot>,
) -> TapeSample {
    let q_wire = out.send_q.unwrap_or(out.q_cmd);
    TapeSample {
        t_s: at.wall_s,
        q_cmd: core::array::from_fn(|i| q_wire[i] as f32),
        q_read: core::array::from_fn(|i| out.q_read[i] as f32),
        status_seq: status.map_or(0, |s| s.seq),
        board_state: board_state_code(status.map(|s| s.board_state)),
        qok: status.map_or(0, |s| s.qok),
        t_read: board_clock(status).0,
        link_s: at.link_s,
        pose: out.pose,
        aim_age_ms: (out.aim_age_s * 1e3) as f32,
    }
}

pub(super) fn telemetry(
    at: Stamps,
    ticks: u64,
    out: &TickOutput,
    engine: &ControlEngine,
    status: Option<&StatusSnapshot>,
    link: (&LinkFlags, LinkCounts),
    jitter: &mut JitterStats,
) -> TelemetrySnapshot {
    let (p50, p99, max) = jitter.summary();
    let (t_read, board_now_s, board_off_s) = board_clock(status);
    let (link_flags, link) = link;
    let flags = u8::from(link_flags.up)
        | (u8::from(out.unreachable) << 1)
        | (u8::from(out.lost_pose) << 2)
        | (u8::from(out.stream_expired) << 3)
        | (u8::from(engine.is_trim_frozen()) << 4)
        | TelemetrySnapshot::trip_flags(out.tripped)
        | (u8::from(status.is_some_and(|s| s.clearable)) << 6);
    TelemetrySnapshot {
        t_s: at.wall_s,
        state: out.state,
        board_state: board_state_code(status.map(|s| s.board_state)),
        mode_kind: out.mode_kind,
        qok: status.map_or(0, |s| s.qok),
        flags,
        drives_packed: status.map_or(0x0555, |s| pack_drives(s.drives)),
        back_byte: status
            .and_then(|s| s.back_mask)
            .map_or(0, |m| 0x80 | (m & 0x3F)),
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
        cfg: status.map_or(0, |s| s.cfg),
        t_read,
        board_now_s,
        board_off_s,
        link_s: at.link_s,
        spacing_violations: out.spacing_violations,
        relabels: out.relabels,
        link,
        crank_shortfalls: out.crank_shortfalls,
        crank_unverified: out.crank_unverified,
        crank_budget_out: out.crank_budget_out,
        abandons: out.abandons,
        resynced: out.resynced,
        tube_exits: out.tube_exits,
        stream_expiries: out.stream_expiries,
        gyro_resid_deg: out.gyro_resid_deg,
        gyro_state: out.gyro_state.code(),
        aim_age_ms: out.aim_age_s * 1e3,
        fw: status.map_or(0, |s| s.fw),
        trim_drops: engine.trim_drops(),
        trim_without: u64::from(engine.drives_without_trim()),
    }
}

/// The board's clock in the latest STATUS, as the telemetry and the tape carry it: each drive's encoder read time, the STATUS's `now` and `off`
/// (G474 s; NaN with no STATUS). Raw: the host masks the legs qok does not set (#1327: the host once stamped every drive with the tick's time).
fn board_clock(st: Option<&StatusSnapshot>) -> ([f64; LEGS], f64, f64) {
    st.map_or(([f64::NAN; LEGS], f64::NAN, f64::NAN), |s| {
        (s.t_s, s.now_s, s.off_s)
    })
}

#[cfg(test)]
mod tests {
    use sp2_core::engine::TickInput;
    use sp2_core::wire::BoardState;

    use super::super::tests::status;
    use super::*;
    use crate::rig::symmetric_ik;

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

    /// The engine says the followed command's age in s; the tape and the telemetry both carry it in ms, and NaN where there is none.
    #[test]
    fn a_ticks_frames_carry_the_commands_age_in_ms() {
        let mut eng = ControlEngine::new(symmetric_ik(), None, 800.0, 16);
        let mut out = eng.step(TickInput {
            t: 0.0,
            link_t: 0.0,
            link_up: true,
            status: None,
            emergency_stop: false,
        });
        let mut said = |age_s: f64| {
            out.aim_age_s = age_s;
            let at = Stamps {
                wall_s: 0.0,
                link_s: 0.0,
            };
            let link = (&LinkFlags::default(), LinkCounts::default());
            let frame = telemetry(at, 1, &out, &eng, None, link, &mut JitterStats::new());
            (tape_sample(at, &out, None).aim_age_ms, frame.aim_age_ms)
        };
        assert_eq!(said(0.0625), (62.5, 62.5));
        let none = said(f64::NAN);
        assert!(none.0.is_nan() && none.1.is_nan());
    }

    /// The telemetry carries the trim drops and whether the engine drives without its trim (#1995): the host learns of a drop
    /// the daemon made, and whether it is now driving with no trim at all (a freeze at the dropped value is not that).
    #[test]
    fn a_ticks_telemetry_carries_the_trim_drops_and_whether_it_drives_without_it() {
        let mut eng = ControlEngine::new(symmetric_ik(), None, 800.0, 16);
        let at = Stamps {
            wall_s: 0.0,
            link_s: 0.0,
        };
        let link = (&LinkFlags::default(), LinkCounts::default());
        let frame = |eng: &ControlEngine, out: &TickOutput| {
            telemetry(at, 1, out, eng, None, link, &mut JitterStats::new())
        };
        let out = eng.step(TickInput {
            t: 0.0,
            link_t: 0.0,
            link_up: true,
            status: None,
            emergency_stop: false,
        });
        let f = frame(&eng, &out);
        assert_eq!((f.trim_drops, f.trim_without), (0, 0));
        eng.trim.dropped = 2;
        eng.trim.cal = Some([0.1; LEGS]);
        eng.trim.target = Some([0.1; LEGS]);
        eng.trim.cur = None;
        let f = frame(&eng, &out);
        assert_eq!((f.trim_drops, f.trim_without), (2, 1));
        eng.trim.cur = Some([0.1; LEGS]); // (frozen at the dropped value: counted, but not driving without it)
        let f = frame(&eng, &out);
        assert_eq!((f.trim_drops, f.trim_without), (2, 0));
    }
}
