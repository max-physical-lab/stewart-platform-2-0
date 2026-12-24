use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::time::{Duration, Instant};

use sp2_core::engine::{EngineCmd, TiltRegion};
use sp2_core::wire::PowerAction;

use crate::client_out::ClientOut;
use crate::protocol::*;
use crate::rt_loop::StagedTrajectory;
use crate::serial_io::IpcToSerial;
use crate::stop_owed::{StopCause, StopSignal};

use super::flush::{forward_serial, send_event};
use super::{IpcChannels, StopWaiters};

pub(super) fn push_rt_cmd(
    out: &mut ClientOut,
    id: u64,
    cmd: EngineCmd,
    ch: &mut IpcChannels,
) -> bool {
    push_rt_action(out, id, RtAction::Engine(cmd), ch)
}

pub(super) fn push_rt_action(
    out: &mut ClientOut,
    id: u64,
    action: RtAction,
    ch: &mut IpcChannels,
) -> bool {
    if ch
        .cmd_tx
        .push(RtCommand {
            ipc_id: Some(id),
            action,
        })
        .is_err()
    {
        return refuse(out, id, "cmd queue full");
    }
    true
}

fn refuse(out: &mut ClientOut, id: u64, why: &str) -> bool {
    send_event(
        out,
        &IpcEvent::Reply {
            id,
            ok: false,
            text: why.to_string(),
        },
    )
}

pub(super) fn dispatch_json_cmd(
    out: &mut ClientOut,
    cmd: IpcCommand,
    shutdown: &AtomicBool,
    estop: &AtomicU64,
    ch: &mut IpcChannels,
    stops: &mut StopWaiters,
) -> bool {
    match cmd {
        IpcCommand::Ping { id } => send_event(
            out,
            &IpcEvent::Reply {
                id,
                ok: true,
                text: format!("pong {PROTOCOL}"),
            },
        ),
        IpcCommand::Stop { id } => {
            StopCause::Operator.raise_on(estop);
            push_rt_cmd(out, id, EngineCmd::Stop, ch)
        }
        IpcCommand::StopConfirm { id } => {
            // A busy latch still represents an urgent stop, but its eventual result is not this request's.
            stops
                .ids
                .retain(|_, (_, started)| started.elapsed() < Duration::from_secs(30));
            if stops.ids.len() >= 256 || stops.next >= StopSignal::MAX_TOKEN {
                StopCause::Operator.raise_on(estop);
                return send_event(
                    out,
                    &IpcEvent::Reply {
                        id,
                        ok: false,
                        text: "stop sent; outcome unavailable".to_string(),
                    },
                );
            }
            stops.next += 1;
            let signal = StopSignal {
                cause: StopCause::Operator,
                token: stops.next,
            };
            if !signal.raise_on(estop) {
                return send_event(
                    out,
                    &IpcEvent::Reply {
                        id,
                        ok: false,
                        text: "stop coalesced; its outcome is unconfirmed".to_string(),
                    },
                );
            }
            stops.ids.insert(signal.token, (id, Instant::now()));
            let _ = ch.cmd_tx.push(RtCommand {
                ipc_id: None,
                action: RtAction::Engine(EngineCmd::Stop),
            });
            true
        }
        IpcCommand::Hold { id } => push_rt_cmd(out, id, EngineCmd::Hold, ch),
        IpcCommand::FreezeTrim { id } => push_rt_cmd(out, id, EngineCmd::FreezeTrim, ch),
        IpcCommand::Power { id, action, leg } => match PowerAction::parse(&action) {
            Ok(act) => {
                // On Power(stop), freeze engine trim/hold without triggering a second duplicate
                // PowerStop frame from rt-tick; the single POWER(stop) goes via ipc_rx -> G474.
                if act == PowerAction::Stop {
                    let _ = ch.cmd_tx.push(RtCommand {
                        ipc_id: None,
                        action: RtAction::Engine(EngineCmd::Stop),
                    });
                }
                forward_serial(
                    out,
                    id,
                    IpcToSerial::Power {
                        ipc_id: id,
                        action: act,
                        leg,
                    },
                    ch,
                )
            }
            Err(e) => send_event(
                out,
                &IpcEvent::Reply {
                    id,
                    ok: false,
                    text: e.0,
                },
            ),
        },
        IpcCommand::Origin { id, turns } => {
            forward_serial(out, id, IpcToSerial::Origin { ipc_id: id, turns }, ch)
        }
        IpcCommand::Config { id, cfg } => {
            forward_serial(out, id, IpcToSerial::Config { ipc_id: id, cfg }, ch)
        }
        IpcCommand::Adopt { id, cfg } => {
            forward_serial(out, id, IpcToSerial::Adopt { ipc_id: id, cfg }, ch)
        }
        IpcCommand::Adoptable { id, crcs } => {
            forward_serial(out, id, IpcToSerial::Adoptable { ipc_id: id, crcs }, ch)
        }
        IpcCommand::QRef { id, q_ref } => {
            forward_serial(out, id, IpcToSerial::QRef { ipc_id: id, q_ref }, ch)
        }
        IpcCommand::ResumeMotion { id, cone } => {
            let region = cone.map(|c| TiltRegion::new(c.home, c.pivot, c.cap_deg));
            if region == Some(None) {
                return refuse(out, id, "cone: not a tilt cone");
            }
            // on the ring the stream's targets take, before the answer they wait for: the engine knows the cone at the first of them
            let told = RtCommand {
                ipc_id: None,
                action: RtAction::Engine(EngineCmd::StreamRegion(region.flatten())),
            };
            if ch.cmd_tx.push(told).is_err() {
                return refuse(out, id, "cmd queue full");
            }
            forward_serial(out, id, IpcToSerial::ResumeMotion { ipc_id: id }, ch)
        }
        IpcCommand::Diag { id, wait_s } => {
            forward_serial(out, id, IpcToSerial::Diag { ipc_id: id, wait_s }, ch)
        }
        IpcCommand::Fan { id, level } => {
            forward_serial(out, id, IpcToSerial::Fan { ipc_id: id, level }, ch)
        }
        IpcCommand::Light { id, level } => {
            forward_serial(out, id, IpcToSerial::Light { ipc_id: id, level }, ch)
        }
        IpcCommand::Mpwr { id, level } => {
            forward_serial(out, id, IpcToSerial::Mpwr { ipc_id: id, level }, ch)
        }
        IpcCommand::Aux { id, text } => {
            forward_serial(out, id, IpcToSerial::Aux { ipc_id: id, text }, ch)
        }
        IpcCommand::LoadTrajectory {
            id,
            traj_id,
            dt,
            poses,
            recovery,
        } => {
            let staged = StagedTrajectory::new(id, traj_id, dt, poses, recovery);
            if let Some(sample) = ch.ik.first_unreachable(staged.poses()) {
                return send_event(
                    out,
                    &IpcEvent::Reply {
                        id,
                        ok: false,
                        text: format!("trajectory sample {sample} is unreachable"),
                    },
                );
            }
            if let Some((t, near)) = staged.first_unreachable_tick(&ch.ik, ch.rate_hz) {
                return send_event(
                    out,
                    &IpcEvent::Reply {
                        id,
                        ok: false,
                        text: format!("trajectory is unreachable at {t:.3} s (near sample {near})"),
                    },
                );
            }
            if ch.traj_tx.push(staged).is_err() {
                return send_event(
                    out,
                    &IpcEvent::Reply {
                        id,
                        ok: false,
                        text: "trajectory queue full".to_string(),
                    },
                );
            }
            true
        }
        IpcCommand::StartTrajectory { id } => push_rt_cmd(
            out,
            id,
            // (the start time is the RT loop's to set: the tick's own time, which is the clock the trajectory is evaluated on)
            EngineCmd::StartTrajectory { start_t: 0.0 },
            ch,
        ),
        IpcCommand::StartRecovery {
            id,
            traj_id,
            expires_at,
        } => push_rt_action(
            out,
            id,
            RtAction::StartRecovery {
                traj_id,
                expires_at,
            },
            ch,
        ),
        IpcCommand::RenewRecovery {
            id,
            traj_id,
            expires_at,
        } => push_rt_action(
            out,
            id,
            RtAction::RenewRecovery {
                traj_id,
                expires_at,
            },
            ch,
        ),
        IpcCommand::SetCalZero { id, cal } => push_rt_cmd(out, id, EngineCmd::SetCalZero(cal), ch),
        IpcCommand::Shutdown { id } => {
            out.end("it asked the daemon to shut down".to_string());
            let _ = send_event(
                out,
                &IpcEvent::Reply {
                    id,
                    ok: true,
                    text: "shutting down".to_string(),
                },
            );
            StopCause::ClientEof.raise_on(estop);
            shutdown.store(true, Ordering::Release);
            false
        }
    }
}

#[cfg(test)]
#[allow(clippy::unwrap_used, clippy::expect_used)]
mod tests {
    use std::sync::Arc;
    use std::time::Instant;

    use rtrb::RingBuffer;

    use super::super::flush::{Drops, flush_to_client};
    use super::super::{AnchorCursor, Held};
    use super::*;
    use crate::client_out::OUT_QUEUE_BYTES;
    use crate::event_tx::EventTx;
    use crate::ipc::tests::quiet_channels;

    /// The cone a stream is certified for reaches the engine ahead of the stream's targets, on their own ring; a motion that names none says so too.
    /// What is no cone is refused and nothing is asked of the board.
    #[test]
    fn resume_motion_tells_the_engine_the_cone_before_it_asks_the_board() {
        let (cmd_tx, mut cmd_rx) = RingBuffer::<RtCommand>::new(8);
        let (serial_tx, mut serial_rx) = RingBuffer::<IpcToSerial>::new(8);
        let mut ch = quiet_channels();
        ch.cmd_tx = EventTx::new(cmd_tx, Arc::clone(&ch.events_refused));
        ch.serial_tx = EventTx::new(serial_tx, Arc::clone(&ch.events_refused));
        let (shutdown, estop) = (AtomicBool::new(false), AtomicU64::new(0));
        let said = |ch: &mut IpcChannels, cone: &str| {
            let json = format!(r#"{{"cmd":"resume_motion","id":7{cone}}}"#);
            assert!(dispatch_json_cmd(
                &mut ClientOut::new(OUT_QUEUE_BYTES),
                serde_json::from_str(&json).unwrap(),
                &shutdown,
                &estop,
                ch,
                &mut StopWaiters::default(),
            ));
        };
        let cone = r#","cone":{"home":[0,0,32.5],"pivot":[0,0,94.925],"cap_deg":21.2}"#;
        let region = TiltRegion::new([0.0, 0.0, 32.5], [0.0, 0.0, 94.925], 21.2);
        assert!(region.is_some());
        for (cone, want) in [(cone, region), ("", None)] {
            said(&mut ch, cone);
            let told = cmd_rx.pop().unwrap().action;
            assert!(
                matches!(told, RtAction::Engine(EngineCmd::StreamRegion(got)) if got == want),
                "the engine was told {told:?}, not {want:?}"
            );
            assert!(matches!(
                serial_rx.pop(),
                Ok(IpcToSerial::ResumeMotion { ipc_id: 7 })
            ));
        }
        said(
            &mut ch,
            r#","cone":{"home":[0,0,32.5],"pivot":[0,0,94.925],"cap_deg":90}"#,
        );
        assert!(cmd_rx.pop().is_err() && serial_rx.pop().is_err());
        // (a full ring to the engine: refused too)
        for n in 0..=8 {
            said(&mut ch, cone);
            assert_eq!(serial_rx.pop().is_ok(), n < 8, "{n} words untaken");
        }
    }

    #[test]
    fn confirmed_stop_coalescing_never_answers_a_different_request() {
        let mut ch = quiet_channels();
        let mut out = ClientOut::new(OUT_QUEUE_BYTES);
        let shutdown = AtomicBool::new(false);
        let estop = AtomicU64::new(0);
        let mut stops = StopWaiters::default();
        assert!(dispatch_json_cmd(
            &mut out,
            IpcCommand::StopConfirm { id: 11 },
            &shutdown,
            &estop,
            &mut ch,
            &mut stops
        ));
        let first = StopSignal::from_word(estop.load(Ordering::Acquire)).unwrap();
        assert_eq!(stops.ids.get(&first.token).map(|(id, _)| *id), Some(11));
        assert!(dispatch_json_cmd(
            &mut out,
            IpcCommand::StopConfirm { id: 12 },
            &shutdown,
            &estop,
            &mut ch,
            &mut stops
        ));
        assert_eq!(
            StopSignal::from_word(estop.swap(0, Ordering::AcqRel)),
            Some(first)
        );
        assert_eq!(stops.ids.len(), 1);

        let mut bytes = Vec::new();
        out.pump(&mut bytes).unwrap();
        let mut reader = FrameReader::new();
        let (_, payload) = reader.try_read(&mut bytes.as_slice()).unwrap().unwrap();
        let reply: serde_json::Value = serde_json::from_slice(&payload).unwrap();
        assert_eq!(reply["id"], 12);
        assert_eq!(reply["ok"], false);
        assert!(reply["text"].as_str().unwrap().contains("unconfirmed"));
    }

    #[test]
    fn full_confirmation_table_does_not_prevent_an_urgent_stop() {
        let mut ch = quiet_channels();
        let mut out = ClientOut::new(OUT_QUEUE_BYTES);
        let shutdown = AtomicBool::new(false);
        let estop = AtomicU64::new(0);
        let mut stops = StopWaiters::default();
        for token in 1..=256 {
            stops.ids.insert(token, (token, Instant::now()));
        }
        assert!(dispatch_json_cmd(
            &mut out,
            IpcCommand::StopConfirm { id: 300 },
            &shutdown,
            &estop,
            &mut ch,
            &mut stops,
        ));
        assert_eq!(
            StopSignal::from_word(estop.swap(0, Ordering::AcqRel)),
            Some(StopSignal {
                cause: StopCause::Operator,
                token: 0
            })
        );
    }

    #[test]
    fn old_session_stop_outcome_cannot_answer_reused_ipc_id() {
        let mut ch = quiet_channels();
        let (mut tx, rx) = RingBuffer::new(4);
        ch.ser_event_rx = rx;
        let mut out = ClientOut::new(OUT_QUEUE_BYTES);
        let mut stops = StopWaiters::default();
        let shutdown = AtomicBool::new(false);
        let estop = AtomicU64::new(0);
        assert!(dispatch_json_cmd(
            &mut out,
            IpcCommand::StopConfirm { id: 1 },
            &shutdown,
            &estop,
            &mut ch,
            &mut stops
        ));
        let old = StopSignal::from_word(estop.swap(0, Ordering::AcqRel)).unwrap();
        stops.ids.clear(); // a new IPC session, whose request ids may start at one again
        assert!(dispatch_json_cmd(
            &mut out,
            IpcCommand::StopConfirm { id: 1 },
            &shutdown,
            &estop,
            &mut ch,
            &mut stops
        ));
        let new = StopSignal::from_word(estop.swap(0, Ordering::AcqRel)).unwrap();
        assert_ne!(old.token, new.token);
        tx.push(crate::stop_owed::signal_answered(old, false, "old refusal"))
            .unwrap();
        let mut tape = Vec::new();
        let mut anchors = AnchorCursor::default();
        let mut drops = Drops::new(&ch);
        assert!(flush_to_client(
            &mut ch,
            &mut tape,
            &mut anchors,
            &mut drops,
            &mut out,
            &mut Held::default(),
            &mut stops
        ));
        assert_eq!(stops.ids.get(&new.token).map(|(id, _)| *id), Some(1));
        let mut bytes = Vec::new();
        out.pump(&mut bytes).unwrap();
        let mut reader = FrameReader::new();
        let mut input = bytes.as_slice();
        let mut events = Vec::new();
        while let Ok(Some((_, payload))) = reader.try_read(&mut input) {
            events.push(serde_json::from_slice::<serde_json::Value>(&payload).unwrap());
        }
        assert!(events.iter().all(|event| event["event"] != "reply"));

        tx.push(crate::stop_owed::signal_answered(new, true, "new accepted"))
            .unwrap();
        assert!(flush_to_client(
            &mut ch,
            &mut tape,
            &mut anchors,
            &mut drops,
            &mut out,
            &mut Held::default(),
            &mut stops,
        ));
        assert!(stops.ids.is_empty());
        let mut bytes = Vec::new();
        out.pump(&mut bytes).unwrap();
        let mut input = bytes.as_slice();
        let mut events = Vec::new();
        while let Ok(Some((_, payload))) = reader.try_read(&mut input) {
            events.push(serde_json::from_slice::<serde_json::Value>(&payload).unwrap());
        }
        assert!(
            events
                .iter()
                .any(|event| event["event"] == "reply" && event["id"] == 1 && event["ok"] == true)
        );
    }

    /// A trajectory whose spline leaves reach between reachable samples is refused with its time, and nothing is staged for the RT loop.
    #[test]
    fn a_trajectory_that_leaves_reach_between_its_samples_is_refused_and_nothing_is_staged() {
        let mut ch = quiet_channels();
        let (traj_tx, mut traj_rx) = RingBuffer::new(1);
        ch.traj_tx = traj_tx;
        let at = |z: f64| [0.0, 0.0, z, 0.0, 0.0, 0.0];
        let mut z_edge = 0.0;
        while ch.ik.first_unreachable(&[at(z_edge + 0.5)]).is_none() {
            z_edge += 0.5;
            assert!(z_edge < 1000.0, "the rig never leaves reach");
        }
        let rest = [0.0; sp2_core::LEGS];
        let poses = vec![rest, rest, at(z_edge), at(z_edge), at(z_edge), rest, rest];
        let mut out = ClientOut::new(OUT_QUEUE_BYTES);
        let shutdown = AtomicBool::new(false);
        let estop = AtomicU64::new(0);
        let mut stops = StopWaiters::default();
        let _ = dispatch_json_cmd(
            &mut out,
            IpcCommand::LoadTrajectory {
                id: 7,
                traj_id: 3,
                dt: 0.02,
                poses,
                recovery: false,
            },
            &shutdown,
            &estop,
            &mut ch,
            &mut stops,
        );
        let mut wire = Vec::new();
        out.pump(&mut wire).unwrap();
        let wire = String::from_utf8_lossy(&wire);
        assert!(wire.contains("\"ok\":false"), "{wire}");
        assert!(wire.contains("trajectory is unreachable at"), "{wire}");
        assert!(traj_rx.pop().is_err(), "a refused trajectory is not staged");
    }
}
