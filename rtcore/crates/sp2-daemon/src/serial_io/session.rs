//! What a connected link receives and what it still owes: each board message taken (`handle_wire_msg`), the frames whose reply is awaited and
//! who is told how each ended.

use std::collections::{HashMap, HashSet};

use sp2_core::AXES;
#[cfg(machine = "stewart")]
use sp2_core::machine::stewart::ImuFeed;
use sp2_core::wire::*;

use crate::event_tx::EventTx;
use crate::protocol::{HealthEvent, IpcEvent};
use crate::stop_owed::{self, StopEnd, StopOwed, StopSignal};

use super::{SerialChannels, SerialConfig, SerialToRt, to_snapshot};

pub(crate) struct ConnState {
    pub pending: HashMap<u16, (ReplyTo, f64)>,
    pub pending_origins: HashMap<u16, [i16; AXES]>,
    /// When the last STATUS was read, on the time its silence is judged on (`LinkTime::status_s`, #1531).
    pub last_rx: f64,
    pub last_cfg_sent: f64,
    /// The config CRC of the board's latest STATUS (the handshake's, then each one read): what `adopt_reported` checks a patch against.
    pub board_cfg: Option<u32>,
    pub driving: bool,
    pub last_fault: Option<String>,
    /// The state of the last STATUS read on this connection: a change is a `board_state` event (#1546).
    pub last_state: Option<BoardState>,
    /// Seqs of the non-Stop power commands written on this connection. A reply that accepts one supersedes an owed stop (#1425).
    pub power_seqs: HashSet<u16>,
    /// The host-silence hold the board reports (HEALTH quiet: its count while quiet now), None when it is not held (SC3, #1199).
    pub held: Option<u32>,
    /// The seq of the MOTION written to end it: its accepted REPLY ends the hold here at once, before the client hears it.
    pub pending_motion: Option<u16>,
    /// The seq of the last Enable written whose processing no STATUS's ack has shown yet (`enables_acked`, #1325).
    pub enable_seq: Option<u16>,
}

/// The owed stop was written on this connection. A host power command written before it is ordered before the stop on the wire, so its
/// reply cannot supersede the stop: only one written after it can (#1425).
pub(crate) fn stop_written(st: &mut ConnState, stop: &mut StopOwed) {
    stop.written();
    st.power_seqs.clear();
}

/// The reply to a host power command other than Stop. An accepted one supersedes the owed stop when it was written after the stop: the host
/// has taken the board back (#1425).
pub(crate) fn power_reply(st: &mut ConnState, stop: &mut StopOwed, seq: u16, ok: bool) {
    if st.power_seqs.remove(&seq) && ok {
        stop.superseded();
    }
}

fn take_state_reply(st: &mut ConnState, seq: u16) -> Option<(ReplyTo, f64)> {
    if matches!(st.pending.get(&seq), Some((ReplyTo::Stop(_), _))) {
        None
    } else {
        st.pending.remove(&seq)
    }
}

pub(crate) fn handle_wire_msg(
    msg: WireMsg,
    cfg: &mut SerialConfig,
    ch: &mut SerialChannels,
    st: &mut ConnState,
    rx_s: f64,
    rx_link_s: f64,
    stop: &mut StopOwed,
) {
    match msg {
        WireMsg::Status(s) => {
            st.board_cfg = Some(s.cfg);
            // The G474 rewrites its fault text a few ms after a fault without changing the state: a new non-empty text is told too.
            let state_changed = st.last_state != Some(s.status.state);
            let fault_text_changed = s.status.fault.is_some() && s.status.fault != st.last_fault;
            if state_changed || fault_text_changed {
                st.last_state = Some(s.status.state);
                let _ = ch.event_tx.push(IpcEvent::BoardState {
                    state: s.status.state.as_str().to_string(),
                    drives: s
                        .status
                        .drives
                        .iter()
                        .map(|d| d.as_str().to_string())
                        .collect(),
                    fault: s.status.fault.clone(),
                });
            }
            if s.status.fault != st.last_fault {
                st.last_fault = s.status.fault.clone();
                let _ = ch.event_tx.push(IpcEvent::BoardFault {
                    fault: s.status.fault.clone(),
                });
            }
            let _ = ch.rt_tx.push(SerialToRt {
                link_up: true,
                status: Some(to_snapshot(&s, &mut ch.turned)),
                held: st.held.is_some(),
            });
        }
        WireMsg::Health(h) => {
            if let Some((begun, quiet_now, _)) = h.quiet {
                st.held = (quiet_now == 1).then_some(begun);
            }
            if let Some(m) = h.mpwr {
                let _ = ch.event_tx.push(IpcEvent::MotorSupply { on: m.on });
            }
            // HEALTH has its own ring (lib.rs): 10 Hz frames must not displace BoardFault or outcomes. A full ring drops its oldest frame and
            // counts it (health_ring.rs), so the newest frame is always kept; each frame carries its receipt (`rx_s`), so a backlog reads old
            // at the host (#1420).
            ch.health_tx.push(HealthEvent::of(&h, rx_s, rx_link_s));
        }
        WireMsg::FollowDiag(d) => {
            let _ = ch
                .event_tx
                .push(IpcEvent::FollowDiag(Box::new((&*d).into())));
        }
        WireMsg::Reply(r) => {
            power_reply(st, stop, r.seq, r.ok);
            if st.pending_motion == Some(r.seq) {
                st.pending_motion = None;
                if r.ok {
                    // The board ended its hold: RT hears it before the client's reply goes out, so the client's next start is not refused.
                    st.held = None;
                    let _ = ch.rt_tx.push(SerialToRt {
                        link_up: true,
                        status: None,
                        held: false,
                    });
                }
            }
            if let Some(turns) = st.pending_origins.remove(&r.seq)
                && r.ok
            {
                for (dst, src) in cfg.turns.iter_mut().zip(turns) {
                    if src != NO_TURN {
                        *dst = src;
                    }
                }
            }
            if let Some((to, _)) = st.pending.remove(&r.seq) {
                let _ = ch
                    .event_tx
                    .push(outcome_event(r.seq, to, Some(r.ok), r.text));
            }
        }
        WireMsg::FanState(f) => {
            if let Some((to, _)) = take_state_reply(st, f.seq) {
                let text = format!(
                    "level={} pm={} duty={} kick={}",
                    f.level, f.pm, f.duty, f.kick
                );
                let _ = ch.event_tx.push(outcome_event(f.seq, to, Some(true), text));
            }
        }
        WireMsg::LightState(l) => {
            if let Some((to, _)) = take_state_reply(st, l.seq) {
                let text = format!("level={}", l.level);
                let _ = ch.event_tx.push(outcome_event(l.seq, to, Some(true), text));
            }
        }
        WireMsg::MpwrState(m) => {
            let _ = ch.event_tx.push(IpcEvent::MotorSupply { on: m.on });
            if let Some((to, _)) = take_state_reply(st, m.seq) {
                let text = format!("on={} ms={} dwell_ms={}", m.on, m.ms, m.dwell_ms);
                let _ = ch.event_tx.push(outcome_event(m.seq, to, Some(true), text));
            }
        }
        WireMsg::AuxLine(a) => {
            #[cfg(machine = "stewart")]
            {
                let imu = sp2_core::imu::parse(&a.text)
                    .and_then(|line| ImuFeed::of(line, rx_link_s.is_finite().then_some(rx_link_s)));
                if let Some(feed) = imu {
                    let _ = ch.imu_tx.push(feed);
                }
            }
            let _ = ch.event_tx.push(IpcEvent::AuxLine {
                seq: a.seq,
                text: a.text,
                rx_link_s: rx_link_s.is_finite().then_some(rx_link_s),
            });
        }
        _ => {}
    }
}

pub(crate) fn expire_pending(
    pending: &mut HashMap<u16, (ReplyTo, f64)>,
    now: f64,
    event_tx: &mut EventTx<IpcEvent>,
) {
    pending.retain(|seq, (to, deadline)| {
        if now >= *deadline {
            let _ = event_tx.push(outcome_event(*seq, *to, None, "reply timeout".to_string()));
            false
        } else {
            true
        }
    });
}

pub(crate) fn fail_pending(
    pending: &mut HashMap<u16, (ReplyTo, f64)>,
    event_tx: &mut EventTx<IpcEvent>,
    why: &str,
) {
    for (seq, (to, _)) in pending.drain() {
        let _ = event_tx.push(outcome_event(seq, to, None, format!("link lost: {why}")));
    }
}

/// Who is told the outcome of a pending frame: a client by its IPC id, or nobody for a steady CONFIG, whose outcome is a
/// `config_reply` event, not a `reply` (#1278), or for a stop the daemon wrote, whose outcome is a `stop_outcome` event (#1303).
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum ReplyTo {
    Client(u64),
    Steady,
    Stop(StopSignal),
}

/// The event that tells a pending frame's outcome. `answer` is the board's (Some(ok)), or None where no reply came: the reply timed
/// out or the link went down, and `text` says which.
fn outcome_event(seq: u16, to: ReplyTo, answer: Option<bool>, text: String) -> IpcEvent {
    match (to, answer) {
        (ReplyTo::Stop(signal), Some(ok)) => stop_owed::signal_answered(signal, ok, &text),
        (ReplyTo::Stop(signal), None) => stop_owed::signal_outcome(
            signal,
            StopEnd::Failed,
            format!("written, no reply: {text}"),
        ),
        (ReplyTo::Client(id), answer) => IpcEvent::Reply {
            id,
            ok: answer.unwrap_or(false),
            text,
        },
        (ReplyTo::Steady, answer) => IpcEvent::ConfigReply {
            seq,
            ok: answer.unwrap_or(false),
            text,
        },
    }
}

#[cfg(all(test, machine = "stewart"))]
mod tests {
    #![allow(clippy::expect_used)]
    use super::*;
    use crate::serial_handshake::tests::serial;
    use crate::stop_owed::StopCause;

    #[test]
    fn aux_events_keep_the_serial_link_receipt_or_explicit_unknown() {
        let (mut ch, _, mut events) = crate::serial_io::offline_tests::channels();
        let mut cfg = serial([0; AXES]);
        let mut st = ConnState {
            pending: HashMap::new(),
            pending_origins: HashMap::new(),
            last_rx: 0.0,
            last_cfg_sent: f64::NEG_INFINITY,
            board_cfg: None,
            driving: false,
            last_fault: None,
            last_state: None,
            power_seqs: HashSet::new(),
            held: None,
            pending_motion: None,
            enable_seq: None,
        };
        for (link_time, expected) in [(4.25, Some(4.25)), (f64::NAN, None)] {
            handle_wire_msg(
                WireMsg::AuxLine(AuxLine {
                    seq: 8,
                    text: "pong 123".to_string(),
                }),
                &mut cfg,
                &mut ch,
                &mut st,
                8.5,
                link_time,
                &mut StopOwed::default(),
            );
            let event = events.pop().expect("AUX event");
            assert!(
                matches!(event, IpcEvent::AuxLine { seq: 8, rx_link_s, .. } if rx_link_s == expected)
            );
        }
    }

    #[test]
    fn stop_reply_keeps_the_token_of_its_own_wire_sequence() {
        let a = StopSignal {
            cause: StopCause::Operator,
            token: 41,
        };
        let b = StopSignal {
            cause: StopCause::Operator,
            token: 42,
        };
        let first = outcome_event(8, ReplyTo::Stop(a), Some(false), "refused".to_string());
        let second = outcome_event(9, ReplyTo::Stop(b), Some(true), "ok".to_string());
        assert!(matches!(
            first,
            IpcEvent::StopOutcome {
                token: Some(41),
                ok: false,
                refused: true,
                ..
            }
        ));
        assert!(matches!(
            second,
            IpcEvent::StopOutcome {
                token: Some(42),
                ok: true,
                refused: false,
                ..
            }
        ));
    }

    #[test]
    fn unrelated_state_with_stop_sequence_cannot_confirm_stop() {
        let (mut ch, _ipc, mut events) = crate::serial_io::offline_tests::channels();
        let mut cfg = serial([0; AXES]);
        let signal = StopSignal {
            cause: StopCause::Operator,
            token: 42,
        };
        let mut st = ConnState {
            pending: HashMap::from([(7, (ReplyTo::Stop(signal), 1.0))]),
            pending_origins: HashMap::new(),
            last_rx: 0.0,
            last_cfg_sent: f64::NEG_INFINITY,
            board_cfg: None,
            driving: false,
            last_fault: None,
            last_state: None,
            power_seqs: HashSet::new(),
            held: None,
            pending_motion: None,
            enable_seq: None,
        };
        let mut stop = StopOwed::default();
        let messages = [
            WireMsg::FanState(FanState {
                seq: 7,
                level: 1,
                pm: 2,
                duty: 3,
                kick: false,
            }),
            WireMsg::LightState(LightState { seq: 7, level: 4 }),
            WireMsg::MpwrState(MpwrState {
                seq: 7,
                on: true,
                ms: 5,
                dwell_ms: 6,
            }),
        ];
        let mut saw_motor_supply = false;
        for msg in messages {
            handle_wire_msg(msg, &mut cfg, &mut ch, &mut st, 0.0, 0.0, &mut stop);
            assert_eq!(st.pending.get(&7), Some(&(ReplyTo::Stop(signal), 1.0)));
            while let Ok(event) = events.pop() {
                if matches!(event, IpcEvent::MotorSupply { on: true }) {
                    saw_motor_supply = true;
                }
                assert!(!matches!(event, IpcEvent::StopOutcome { .. }));
            }
        }
        assert!(saw_motor_supply);
        handle_wire_msg(
            WireMsg::Reply(Reply {
                seq: 7,
                ok: true,
                text: "actual stop".to_string(),
            }),
            &mut cfg,
            &mut ch,
            &mut st,
            0.0,
            0.0,
            &mut stop,
        );
        assert!(!st.pending.contains_key(&7));
        assert!(matches!(
            events.pop(),
            Ok(IpcEvent::StopOutcome {
                token: Some(42),
                ok: true,
                ..
            })
        ));
    }

    fn drain(rx: &mut rtrb::Consumer<IpcEvent>) -> Vec<IpcEvent> {
        std::iter::from_fn(|| rx.pop().ok()).collect()
    }

    #[test]
    fn a_power_reply_supersedes_the_owed_stop_only_when_its_command_came_after_the_stop() {
        let mut st = ConnState {
            pending: HashMap::new(),
            pending_origins: HashMap::new(),
            last_rx: 0.0,
            last_cfg_sent: f64::NEG_INFINITY,
            board_cfg: None,
            driving: false,
            last_fault: None,
            last_state: None,
            power_seqs: HashSet::new(),
            held: None,
            pending_motion: None,
            enable_seq: None,
        };
        let mut stop = StopOwed::default();
        st.power_seqs.insert(5); // an Enable written before the operator's Stop
        stop.raise(StopCause::Operator);
        stop_written(&mut st, &mut stop);
        power_reply(&mut st, &mut stop, 5, true); // its ok reply lands after the stop was written
        assert!(
            stop.is_owed(),
            "an Enable written before the stop must not clear it"
        );
        st.power_seqs.insert(6); // an Enable the host sends after the stop
        power_reply(&mut st, &mut stop, 6, false);
        assert!(stop.is_owed(), "a refused Enable does not clear it");
        st.power_seqs.insert(7);
        power_reply(&mut st, &mut stop, 7, true);
        assert!(
            !stop.is_owed(),
            "an accepted Enable written after the stop supersedes it"
        );
    }

    #[test]
    fn steady_config_timeout_is_a_config_reply_and_a_client_timeout_stays_a_reply() {
        let (tx, mut rx) = rtrb::RingBuffer::<IpcEvent>::new(8);
        let mut tx = EventTx::new(tx, Default::default());
        let mut pending = HashMap::new();
        pending.insert(4u16, (ReplyTo::Steady, 1.0));
        pending.insert(5u16, (ReplyTo::Client(9), 1.0));
        expire_pending(&mut pending, 2.0, &mut tx);
        assert!(pending.is_empty());
        let got = drain(&mut rx);
        assert_eq!(got.len(), 2);
        assert!(got.iter().any(|e| matches!(
            e,
            IpcEvent::ConfigReply { seq: 4, ok: false, text } if text.as_str() == "reply timeout"
        )));
        assert!(got.iter().any(|e| matches!(
            e,
            IpcEvent::Reply { id: 9, ok: false, text } if text.as_str() == "reply timeout"
        )));
    }

    /// #1303: a stop the daemon wrote is pending on its seq. Its reply tells the board's answer; no reply by the timeout, or a link
    /// lost before it, is a failed stop, never a taken one.
    #[test]
    fn a_written_stop_ends_as_taken_refused_or_failed_by_its_reply() {
        let (tx, mut rx) = rtrb::RingBuffer::<IpcEvent>::new(8);
        let mut tx = EventTx::new(tx, Default::default());
        let mut pending = HashMap::new();
        pending.insert(1u16, (ReplyTo::Stop(StopCause::Operator.into()), 1.0));
        pending.insert(2u16, (ReplyTo::Stop(StopCause::Trip.into()), 9.0));
        expire_pending(&mut pending, 2.0, &mut tx);
        fail_pending(&mut pending, &mut tx, "port closed");
        let ends = |evs: Vec<IpcEvent>| -> Vec<(String, bool, bool, String)> {
            evs.into_iter()
                .filter_map(|e| match e {
                    IpcEvent::StopOutcome {
                        cause,
                        ok,
                        refused,
                        text,
                        ..
                    } => Some((cause, ok, refused, text)),
                    _ => None,
                })
                .collect()
        };
        assert_eq!(
            ends(drain(&mut rx)),
            vec![
                (
                    "operator".to_string(),
                    false,
                    false,
                    "written, no reply: reply timeout".to_string()
                ),
                (
                    "trip".to_string(),
                    false,
                    false,
                    "written, no reply: link lost: port closed".to_string()
                ),
            ]
        );
        let replied = [
            outcome_event(
                3,
                ReplyTo::Stop(StopCause::LinkLoss.into()),
                Some(true),
                String::new(),
            ),
            outcome_event(
                4,
                ReplyTo::Stop(StopCause::Operator.into()),
                Some(false),
                "stop: not while off".to_string(),
            ),
        ];
        assert_eq!(
            ends(replied.into()),
            vec![
                (
                    "link_loss".to_string(),
                    true,
                    false,
                    "the board accepted it".to_string()
                ),
                (
                    "operator".to_string(),
                    false,
                    true,
                    "the board refused it: stop: not while off".to_string()
                ),
            ]
        );
    }

    #[test]
    fn a_link_loss_fails_a_steady_config_as_a_config_reply() {
        let (tx, mut rx) = rtrb::RingBuffer::<IpcEvent>::new(4);
        let mut tx = EventTx::new(tx, Default::default());
        let mut pending = HashMap::new();
        pending.insert(7u16, (ReplyTo::Steady, 9.0));
        fail_pending(&mut pending, &mut tx, "port closed");
        assert!(pending.is_empty());
        let got = drain(&mut rx);
        assert!(matches!(
            got.as_slice(),
            [IpcEvent::ConfigReply { seq: 7, ok: false, text }] if text.as_str() == "link lost: port closed"
        ));
    }
}
