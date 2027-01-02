use serde::{Deserialize, Serialize};
use sp2_core::AXES;
use sp2_core::engine::{Abandoned, BlindNote, EngineCmd, GyroState, ModeKind, TubeExit};
use sp2_core::safety::GuardTrip;

use super::IpcEvent;

/// Zero-alloc (`Copy`) command wrapper carrying an optional IPC request id for real engine ACKs.
#[derive(Debug, Clone, Copy)]
pub struct RtCommand {
    pub ipc_id: Option<u64>,
    pub action: RtAction,
}

#[derive(Debug, Clone, Copy)]
pub enum RtAction {
    Engine(EngineCmd),
    StartRecovery { traj_id: u64, expires_at: f64 },
    RenewRecovery { traj_id: u64, expires_at: f64 },
}

/// Zero-alloc (`Copy`) event from `rt-tick` to `ipc-bridge` (formatted into JSON off-RT).
#[derive(Debug, Clone, Copy)]
pub enum RtEvent {
    CmdReply {
        id: u64,
        ok: bool,
        code: &'static str,
    },
    TrajReply {
        id: u64,
        ok: bool,
        samples: usize,
        busy: bool,
        not_driving: bool,
    },
    Trip(GuardTrip),
    /// The engine abandoned the motion in hand (`ControlEngine::invalidate_motion`, #1525).
    Abandoned(Abandoned),
    /// The commanded pose left the tube of certified stream targets (`Tube::observe`, #1539): the first tick of an excursion.
    TubeExit(TubeExit),
    /// The moving-gyro alarm has been blind for longer than a gap and its refill (`GyroAlarm::last_blind`).
    GyroBlind(BlindNote),
}

/// A mode's word on the wire (`motion_abandoned`'s `mode`), as the host matches it: fixed here, not the enum's Debug name.
fn mode_word(mode: ModeKind) -> &'static str {
    match mode {
        ModeKind::Hold => "Hold",
        ModeKind::Trajectory => "Trajectory",
        ModeKind::PoseStream => "PoseStream",
    }
}

impl RtEvent {
    pub fn into_ipc(self) -> IpcEvent {
        match self {
            Self::CmdReply { id, ok, code } => IpcEvent::Reply {
                id,
                ok,
                text: code.to_string(),
            },
            Self::TrajReply {
                id,
                ok,
                samples,
                busy,
                not_driving,
            } => IpcEvent::Reply {
                id,
                ok,
                text: if ok {
                    format!("loaded {samples} samples")
                } else if busy {
                    "cannot load trajectory while another trajectory is playing".to_string()
                } else if not_driving {
                    "driving not allowed: a hold, a pending stop, a host stall or the link refuses drives".to_string()
                } else {
                    "trajectory invalid or exceeds capacity".to_string()
                },
            },
            Self::Trip(trip) => IpcEvent::Trip {
                reason: trip.to_string(),
            },
            Self::TubeExit(e) => IpcEvent::TubeExit {
                pose: e.pose,
                dist_mm: e.dist,
            },
            Self::GyroBlind(n) => IpcEvent::GyroBlind {
                state: GyroState::Blind(n.cause).code(),
                since_link_s: n.since_link_s,
                blind_s: n.blind_s,
            },
            Self::Abandoned(a) => IpcEvent::MotionAbandoned {
                reason: a.cause.to_string(),
                mode: mode_word(a.mode).to_string(),
                traj_id: a.traj_id,
            },
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ConfigPatch {
    pub addr: [u8; AXES],
    pub sign: [i8; AXES],
    pub turns: [i16; AXES],
    pub current: [u16; AXES],
    pub q_ref: Option<[Option<f32>; AXES]>,
}

/// A certified tilt cone as the host names it (`kin/tilt.py` TiltCone): the level pose and the pivot (mm), the cap (deg).
#[derive(Debug, Clone, Copy, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ConeSpec {
    pub home: [f64; 3],
    pub pivot: [f64; 3],
    pub cap_deg: f64,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(tag = "cmd", rename_all = "snake_case", deny_unknown_fields)]
pub enum IpcCommand {
    Ping {
        id: u64,
    },
    Stop {
        id: u64,
    },
    /// Like Stop, but the reply is the board's result, correlated to this request.
    StopConfirm {
        id: u64,
    },
    Hold {
        id: u64,
    },
    /// Freeze the trim where it is (a Stop's freeze the daemon did not itself see: a script stop
    /// holds the machine in the host, and its run sends this, #1678). Answered by the RT loop's
    /// apply, like `Hold`.
    FreezeTrim {
        id: u64,
    },
    /// The explicit request for a new motion (SC3, #1199): ends the board's host-silence hold with a MOTION naming it. Answered ok with no
    /// frame when the board reports no hold; refused when the board refuses (its hold changed). `cone`: the new motion is a stream whose every
    /// target lies in this certified tilt cone (`TiltRegion`); without one, whatever the stream before was certified for ends here.
    ResumeMotion {
        id: u64,
        #[serde(default)]
        cone: Option<ConeSpec>,
    },
    Power {
        id: u64,
        action: String,
        leg: Option<u8>,
    },
    Origin {
        id: u64,
        turns: [i16; AXES],
    },
    Config {
        id: u64,
        cfg: ConfigPatch,
    },
    /// The board already holds `cfg` (its reported CRC equals the patch's): the daemon takes it as its expected config, writing no frame.
    /// Refused with the reason, and nothing changed, unless the board's latest STATUS reports that CRC (#1331).
    Adopt {
        id: u64,
        cfg: ConfigPatch,
    },
    /// The config CRCs the board may keep without a CONFIG over them (a calibration journal's pending ORIGIN, #1348): the daemon owns the
    /// set; the host's spawn config seeds it and this replaces it (realsession clears it once reconcile settles the journal).
    Adoptable {
        id: u64,
        crcs: Vec<u32>,
    },
    /// The reference every CONFIG the daemon writes carries (the handshake's, a resend after a G474 reboot): where the host last saw each
    /// crank at rest, as its keeper names it (host/safety/lastpose.py `boot_ref`, else home). The host owns it and sends it whenever it
    /// moves; the daemon stores it and derives nothing from the board's reads (#1513).
    QRef {
        id: u64,
        q_ref: [Option<f32>; AXES],
    },
    Diag {
        id: u64,
        wait_s: f64,
    },
    Fan {
        id: u64,
        level: u16,
    },
    Light {
        id: u64,
        level: u16,
    },
    Mpwr {
        id: u64,
        level: u8,
    },
    Aux {
        id: u64,
        text: String,
    },
    /// One piece of the path `traj_id`: its samples from `first` on, of the `of` it has. The pieces come in order, the next after the answer to
    /// this one; the last one's answer says whether the path is staged.
    LoadTrajectory {
        id: u64,
        traj_id: u64,
        dt: f64,
        first: usize,
        of: usize,
        poses: Vec<[f64; AXES]>,
        #[serde(default)]
        recovery: bool,
    },
    /// Starts the path `traj_id`, refused unless it is the one staged.
    StartTrajectory {
        id: u64,
        traj_id: u64,
    },
    StartRecovery {
        id: u64,
        traj_id: u64,
        expires_at: f64,
    },
    RenewRecovery {
        id: u64,
        traj_id: u64,
        expires_at: f64,
    },
    SetCalZero {
        id: u64,
        cal: Option<[f64; AXES]>,
    },
    Shutdown {
        id: u64,
    },
}

#[cfg(test)]
#[allow(clippy::unwrap_used, clippy::expect_used)]
mod tests {
    use super::*;

    /// The host's Stop sends `freeze_trim` (host/rtclient/protocol.py `CMD_FREEZE_TRIM`, #1678):
    /// the word and its id are the wire, so a rename must not pass silently.
    #[test]
    fn a_freeze_trim_command_is_the_hosts_word_with_its_id() {
        let cmd: IpcCommand =
            serde_json::from_str(r#"{"cmd":"freeze_trim","id":7}"#).expect("parses");
        assert!(matches!(cmd, IpcCommand::FreezeTrim { id: 7 }));
    }

    /// A cone a field short, or with one nobody knows, is no command: never a cone about a pivot of zeros.
    #[test]
    fn a_cone_is_named_whole() {
        let parses = |cone: &str| {
            let json = format!(r#"{{"cmd":"resume_motion","id":7,"cone":{{{cone}}}}}"#);
            serde_json::from_str::<IpcCommand>(&json).is_ok()
        };
        let (home, pivot, cap) = (
            r#""home":[0,0,32.5]"#,
            r#""pivot":[0,0,94.925]"#,
            r#""cap_deg":21.2"#,
        );
        assert!(parses(&format!("{home},{pivot},{cap}")));
        for bad in [
            format!("{pivot},{cap}"),
            format!("{home},{cap}"),
            format!("{home},{pivot}"),
            format!(r#"{home},{pivot},{cap},"yaw_deg":3"#),
        ] {
            assert!(!parses(&bad), "{bad}");
        }
    }

    /// The host matches these words (host/served/realwatch.py `daemon_dropped`): a renamed variant must not change the wire (#1525).
    #[test]
    fn an_abandon_goes_out_with_fixed_mode_words_and_its_trajectory_id() {
        use sp2_core::engine::{Abandon, Abandoned};
        let event = |mode, traj_id| {
            serde_json::to_value(
                RtEvent::Abandoned(Abandoned {
                    cause: Abandon::LinkClockUnreadable,
                    mode,
                    traj_id,
                })
                .into_ipc(),
            )
            .expect("serializes")
        };
        let v = event(ModeKind::Trajectory, Some(7));
        assert_eq!(v["event"], "motion_abandoned");
        assert_eq!(v["reason"], "the link clock could not be read");
        assert_eq!(
            (v["mode"].as_str(), v["traj_id"].as_u64()),
            (Some("Trajectory"), Some(7))
        );
        let v = event(ModeKind::PoseStream, None);
        assert_eq!(
            (v["mode"].as_str(), v["traj_id"].is_null()),
            (Some("PoseStream"), true)
        );
        assert_eq!(mode_word(ModeKind::Hold), "Hold");
    }

    /// A trip clears on the first on-tick after an Enable and by no command: a client that sends `clear_trip` gets an invalid command, not a clear.
    #[test]
    fn the_clear_trip_command_is_gone() {
        assert!(serde_json::from_str::<IpcCommand>(r#"{"cmd":"clear_trip","id":1}"#).is_err());
    }

    /// The host matches `tube_exit` (host/rtclient/eventrows.py `tube_exit`): the word and the fields are the wire (#1539).
    #[test]
    fn a_tube_exit_goes_out_with_its_pose_and_distance() {
        let pose: [f64; AXES] = core::array::from_fn(|i| [1.0, 2.0, 3.0, 0.5, -0.5, 0.25][i]);
        let v = serde_json::to_value(RtEvent::TubeExit(TubeExit { pose, dist: 2.75 }).into_ipc())
            .expect("serializes");
        assert_eq!(v["event"], "tube_exit");
        assert_eq!(v["dist_mm"], 2.75);
        assert_eq!(v["pose"], serde_json::json!(pose));
    }

    /// The host matches `gyro_blind` (host/rtclient/eventrows.py `gyro_blind`): the word, the fields and the state code are the wire.
    #[test]
    fn a_gyro_blind_goes_out_with_its_state_code_and_times() {
        use sp2_core::engine::Blind;
        let note = BlindNote {
            cause: Blind::Range,
            since_link_s: 12.5,
            blind_s: 1.0,
        };
        let v = serde_json::to_value(RtEvent::GyroBlind(note).into_ipc()).expect("serializes");
        assert_eq!(v["event"], "gyro_blind");
        assert_eq!(v["state"], 6, "Range is code 6: GYRO_STATES[6]");
        assert_eq!(v["since_link_s"], 12.5);
        assert_eq!(v["blind_s"], 1.0);
    }

    /// A load refused because the machine is not driving reads as that, not as an invalid trajectory (#1508).
    #[test]
    fn a_load_refused_for_driving_says_driving_not_allowed() {
        let event = RtEvent::TrajReply {
            id: 8,
            ok: false,
            samples: 3,
            busy: false,
            not_driving: true,
        }
        .into_ipc();
        assert!(
            matches!(&event, IpcEvent::Reply { ok: false, text, .. } if text.starts_with("driving not allowed")),
            "{event:?}"
        );
    }
}
