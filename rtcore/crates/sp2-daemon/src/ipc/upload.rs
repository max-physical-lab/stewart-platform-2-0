//! A path from the client, in pieces: a Stop sent meanwhile waits for one piece, not for the whole path. Each piece is answered by itself, so the
//! client sends the next when nothing of this one is left to read. What takes long is judged once the path is whole, in slices (`judge`), and
//! the client's commands are read between two of them.

use std::mem;

use sp2_core::AXES;
use sp2_core::engine::{MAX_TRAJ_SAMPLES, TrajectoryStore};
use sp2_core::machine::{OverLimit, first_over_limit};

use crate::client_out::ClientOut;
use crate::protocol::IpcEvent;
use crate::rt_loop::StagedTrajectory;

use super::IpcChannels;
use super::dispatch::refuse;
use super::flush::send_event;

/// The ticks judged between two reads of the client's commands: about 1 ms of work.
const SLICE_TICKS: u64 = 1024;

/// What every piece says of the path it belongs to.
#[derive(Debug, Clone, Copy, PartialEq)]
pub(crate) struct Path {
    pub traj_id: u64,
    pub dt: f64,
    /// How many samples the whole path has.
    pub of: usize,
    pub recovery: bool,
}

/// The one path under way. A first piece starts another in its place; a piece that is refused leaves it as it was.
#[derive(Default)]
pub(crate) enum Upload {
    #[default]
    None,
    Coming(Path, Vec<[f64; AXES]>),
    /// All of it is here, and judged up to the tick `next`: the answer to its last piece is owed.
    Whole {
        staged: StagedTrajectory,
        store: TrajectoryStore,
        next: u64,
    },
}

impl Upload {
    pub(super) fn judging(&self) -> bool {
        matches!(self, Self::Whole { .. })
    }
}

/// Takes the samples of `path` from `first` on. Returns whether the client's session goes on, as the other commands do.
pub(super) fn take(
    out: &mut ClientOut,
    ch: &mut IpcChannels,
    id: u64,
    path: Path,
    first: usize,
    poses: &[[f64; AXES]],
) -> bool {
    if path.of > MAX_TRAJ_SAMPLES {
        return refuse(
            out,
            id,
            &format!("trajectory is longer than {MAX_TRAJ_SAMPLES} samples"),
        );
    }
    if first == 0 {
        let before = mem::replace(
            &mut ch.upload,
            Upload::Coming(path, Vec::with_capacity(path.of)),
        );
        if let Upload::Whole { staged, .. } = before
            && !refuse(out, staged.ipc_id(), "another trajectory came in its place")
        {
            return false;
        }
    }
    let Upload::Coming(coming, got) = &mut ch.upload else {
        return refuse(out, id, "not the piece that comes next");
    };
    if *coming != path || got.len() != first || poses.is_empty() || poses.len() > path.of - first {
        return refuse(out, id, "not the piece that comes next");
    }
    if let Some(k) = ch.ik.first_unreachable(poses) {
        return refuse(
            out,
            id,
            &format!("trajectory sample {} is unreachable", first + k),
        );
    }
    got.extend_from_slice(poses);
    if got.len() < path.of {
        return send_event(
            out,
            &IpcEvent::Reply {
                id,
                ok: true,
                text: format!("{} of {} samples", got.len(), path.of),
            },
        );
    }
    let staged = StagedTrajectory::new(id, path.traj_id, path.dt, mem::take(got), path.recovery);
    let Some(store) = staged.stored() else {
        ch.upload = Upload::None;
        return refuse(out, id, "trajectory invalid");
    };
    ch.upload = Upload::Whole {
        staged,
        store,
        next: 0,
    };
    true
}

/// Judges the next slice of a whole path's ticks and stages it for the RT loop after the last: the RT loop then answers its last piece.
pub(super) fn judge(out: &mut ClientOut, ch: &mut IpcChannels) -> bool {
    let Upload::Whole {
        staged,
        store,
        next,
    } = &mut ch.upload
    else {
        return true;
    };
    let ticks = store.ticks(ch.rate_hz);
    let slice = *next..ticks.min(*next + SLICE_TICKS);
    *next = slice.end;
    if let Some((t, axis, over)) = first_over_limit(store, ch.rate_hz, slice.clone()) {
        let id = staged.ipc_id();
        ch.upload = Upload::None;
        let asked = match over {
            OverLimit::Speed => "speed than it has",
            OverLimit::Acceleration => "acceleration than it may",
        };
        return refuse(
            out,
            id,
            &format!("trajectory asks axis {axis} for more {asked} at {t:.3} s"),
        );
    }
    if let Some((t, near)) = store.first_unreachable_tick(&ch.ik, ch.rate_hz, slice) {
        let id = staged.ipc_id();
        ch.upload = Upload::None;
        return refuse(
            out,
            id,
            &format!("trajectory is unreachable at {t:.3} s (near sample {near})"),
        );
    }
    if *next < ticks {
        return true;
    }
    let id = staged.ipc_id();
    if let Upload::Whole { staged, .. } = mem::take(&mut ch.upload)
        && ch.traj_tx.push(staged).is_err()
    {
        return refuse(out, id, "trajectory queue full");
    }
    true
}

#[cfg(all(test, machine = "stewart"))]
#[allow(clippy::unwrap_used, clippy::expect_used)]
mod tests {
    use rtrb::{Consumer, RingBuffer};

    use super::*;
    use crate::client_out::OUT_QUEUE_BYTES;
    use crate::ipc::tests::quiet_channels;
    use crate::protocol::FrameReader;

    const REST: [f64; AXES] = [0.0; AXES];

    /// The upload with the ring its paths are staged on, and the answers it has given.
    struct Bench {
        ch: IpcChannels,
        out: ClientOut,
        staged: Consumer<StagedTrajectory>,
    }

    impl Bench {
        fn new() -> Self {
            let mut ch = quiet_channels();
            let (traj_tx, staged) = RingBuffer::new(1);
            ch.traj_tx = traj_tx;
            let out = ClientOut::new(OUT_QUEUE_BYTES);
            Self { ch, out, staged }
        }

        fn piece(&mut self, id: u64, path: Path, first: usize, poses: &[[f64; AXES]]) {
            assert!(take(&mut self.out, &mut self.ch, id, path, first, poses));
        }

        /// Judges the path to its end: the slices that took.
        fn judged(&mut self) -> u64 {
            let mut slices = 0;
            while self.ch.upload.judging() {
                assert!(judge(&mut self.out, &mut self.ch));
                slices += 1;
            }
            slices
        }

        fn answers(&mut self) -> Vec<(u64, bool, String)> {
            let mut wire = Vec::new();
            self.out.pump(&mut wire).unwrap();
            let (mut bytes, mut reader) = (wire.as_slice(), FrameReader::new());
            let mut got = Vec::new();
            while let Ok(Some((_, payload))) = reader.try_read(&mut bytes) {
                let ev: serde_json::Value = serde_json::from_slice(&payload).unwrap();
                got.push((
                    ev["id"].as_u64().unwrap(),
                    ev["ok"].as_bool().unwrap(),
                    ev["text"].as_str().unwrap().to_string(),
                ));
            }
            got
        }
    }

    fn path(traj_id: u64, dt: f64, of: usize) -> Path {
        Path {
            traj_id,
            dt,
            of,
            recovery: false,
        }
    }

    /// A trajectory whose spline leaves reach between reachable samples is refused with its time, and nothing is staged for the RT loop.
    #[test]
    fn a_trajectory_that_leaves_reach_between_its_samples_is_refused_and_nothing_is_staged() {
        let mut b = Bench::new();
        let at = |z: f64| [0.0, 0.0, z, 0.0, 0.0, 0.0];
        let mut z_edge = 0.0;
        while b.ch.ik.first_unreachable(&[at(z_edge + 0.5)]).is_none() {
            z_edge += 0.5;
            assert!(z_edge < 1000.0, "the rig never leaves reach");
        }
        let poses = [REST, REST, at(z_edge), at(z_edge), at(z_edge), REST, REST];
        let way = path(3, 0.02, poses.len());
        b.piece(6, way, 0, &poses[..4]);
        b.piece(7, way, 4, &poses[4..]);
        b.judged();
        let answers = b.answers();
        assert_eq!((answers[0].0, answers[0].1), (6, true), "{answers:?}");
        assert_eq!((answers[1].0, answers[1].1), (7, false), "{answers:?}");
        assert!(
            answers[1].2.contains("trajectory is unreachable at"),
            "{answers:?}"
        );
        // a sample out of reach: named by its place in the whole path, by the piece that brings it
        b.piece(8, way, 0, &poses[..4]);
        b.piece(9, way, 4, &[REST, at(z_edge + 0.5), REST]);
        assert_eq!(
            b.answers()[1],
            (9, false, "trajectory sample 5 is unreachable".to_string())
        );
        assert!(
            b.staged.pop().is_err(),
            "a refused trajectory is not staged"
        );
    }

    /// #2042: the pieces of one path make it, in their order, and it is staged when its last tick is judged; between two slices the daemon's loop
    /// reads the client's commands. A piece of another path, or one out of its place, changes nothing.
    #[test]
    fn a_path_is_staged_whole_after_its_last_slice_and_no_other_piece_gets_into_it() {
        let mut b = Bench::new();
        let poses: Vec<[f64; AXES]> = (0..400)
            .map(|k| [0.0, 0.0, 0.005 * f64::from(k), 0.0, 0.0, 0.0])
            .collect();
        let way = path(5, 0.01, poses.len());
        b.piece(1, way, 0, &poses[..200]);
        b.piece(2, path(4, 0.01, poses.len()), 200, &poses[200..]);
        b.piece(3, way, 100, &poses[100..300]);
        b.piece(4, way, 200, &poses[..201]);
        assert!(!b.ch.upload.judging());
        b.piece(5, way, 200, &poses[200..]);
        let told: Vec<(u64, bool)> = b.answers().iter().map(|a| (a.0, a.1)).collect();
        assert_eq!(told, [(1, true), (2, false), (3, false), (4, false)]);
        // 399 samples of 10 ms on a grid of 800 Hz: 3193 ticks, the commands read about every 1000
        assert_eq!(b.judged(), 4);
        let staged = b.staged.pop().unwrap();
        assert_eq!(staged.ipc_id(), 5, "the last piece's request is answered");
        let store = staged.stored().unwrap();
        assert_eq!((store.id(), store.len()), (5, poses.len()));
        assert!((store.eval(3.0).0[2] - 1.5).abs() < 1e-9);
        assert!(b.answers().is_empty(), "the RT loop answers the last piece");
    }

    /// Two paths sent at the same time: the one that began last is staged, and the other's sender is told, whether it still had pieces to send
    /// or waited for the answer to its last.
    #[test]
    fn a_path_that_begins_takes_the_place_of_the_one_under_way() {
        let mut b = Bench::new();
        let (a, c) = (path(1, 0.01, 4), path(2, 0.01, 2));
        b.piece(11, a, 0, &[REST; 2]);
        b.piece(21, c, 0, &[REST; 2]);
        b.piece(12, a, 2, &[REST; 2]);
        b.piece(22, c, 0, &[REST; 2]);
        b.judged();
        let told: Vec<(u64, bool)> = b.answers().iter().map(|a| (a.0, a.1)).collect();
        assert_eq!(told, [(11, true), (12, false), (21, false)]);
        let staged = b.staged.pop().unwrap();
        assert_eq!((staged.ipc_id(), staged.stored().unwrap().id()), (22, 2));
    }
}

#[cfg(all(test, machine = "gimbal"))]
#[allow(clippy::unwrap_used, clippy::expect_used)]
mod gimbal_tests {
    use rtrb::RingBuffer;
    use sp2_core::machine::SPEED_MAX;
    use sp2_core::safety::RAMP;

    use super::*;
    use crate::client_out::OUT_QUEUE_BYTES;
    use crate::ipc::quiet_channels;

    /// A path whose acceleration an axis cannot follow is refused at the upload; a gentle one is staged.
    #[test]
    fn a_path_over_an_axis_acceleration_is_refused_at_the_upload() {
        let path = |of| Path {
            traj_id: 1,
            dt: 0.01,
            of,
            recovery: false,
        };
        // speed up at `a` deg/s^2 for a quarter second, then shed it for another: however far the axis turns
        let run = |a: f64| -> Vec<[f64; AXES]> {
            (0..=50)
                .map(|k| {
                    let t = 0.01 * f64::from(k);
                    let s = if t <= 0.25 {
                        0.5 * a * t * t
                    } else {
                        a * 0.0625 - 0.5 * a * (0.5 - t) * (0.5 - t)
                    };
                    [s, 0.0]
                })
                .collect()
        };
        for (a, staged_one) in [(100.0, true), (1400.0, false)] {
            let mut ch = quiet_channels();
            let (traj_tx, mut staged) = RingBuffer::new(1);
            ch.traj_tx = traj_tx;
            let mut out = ClientOut::new(OUT_QUEUE_BYTES);
            let poses = run(a);
            assert!(take(&mut out, &mut ch, 1, path(poses.len()), 0, &poses));
            while ch.upload.judging() {
                assert!(judge(&mut out, &mut ch));
            }
            assert_eq!(staged.pop().is_ok(), staged_one, "{a} deg/s^2");
            if !staged_one {
                let mut wire = Vec::new();
                out.pump(&mut wire).unwrap();
                assert!(String::from_utf8_lossy(&wire).contains("more acceleration"));
            }
        }
        // gentle all along, but it ends moving, just before a tick: the stop dead there is what is refused
        let dt = 200.99 / 800.0 / 50.0;
        let poses: Vec<[f64; AXES]> = (0..=50)
            .map(|k| [50.0 * (dt * f64::from(k)).powi(2), 0.0])
            .collect();
        let mut ch = quiet_channels();
        let (traj_tx, mut staged) = RingBuffer::new(1);
        ch.traj_tx = traj_tx;
        let mut out = ClientOut::new(OUT_QUEUE_BYTES);
        let moving = Path {
            dt,
            ..path(poses.len())
        };
        assert!(take(&mut out, &mut ch, 1, moving, 0, &poses));
        while ch.upload.judging() {
            assert!(judge(&mut out, &mut ch));
        }
        assert!(staged.pop().is_err(), "a path that ends moving");
    }

    /// A gentle path whose speed passes what the drive has, less the ramps, is refused for it; one just under is staged.
    #[test]
    fn a_path_faster_than_an_axis_drive_is_refused_at_the_upload() {
        let most = SPEED_MAX[0] - 2.0 * RAMP.to_degrees();
        for (f, staged_one) in [(0.99, true), (1.001, false), (1.01, false)] {
            // from rest to `f * most` and back: a raised cosine of speed over 6 s, under 800 deg/s^2 all along
            let (peak, over) = (f * most, 6.0);
            let poses: Vec<[f64; AXES]> = (0..=600)
                .map(|k| {
                    let t = 0.01 * f64::from(k);
                    let w = std::f64::consts::TAU / over;
                    [0.5 * peak * (t - (w * t).sin() / w), 0.0]
                })
                .collect();
            let mut ch = quiet_channels();
            let (traj_tx, mut staged) = RingBuffer::new(1);
            ch.traj_tx = traj_tx;
            let mut out = ClientOut::new(OUT_QUEUE_BYTES);
            let way = Path {
                traj_id: 1,
                dt: 0.01,
                of: poses.len(),
                recovery: false,
            };
            assert!(take(&mut out, &mut ch, 1, way, 0, &poses));
            while ch.upload.judging() {
                assert!(judge(&mut out, &mut ch));
            }
            assert_eq!(staged.pop().is_ok(), staged_one, "{f} of {most} deg/s");
            if !staged_one {
                let mut wire = Vec::new();
                out.pump(&mut wire).unwrap();
                assert!(String::from_utf8_lossy(&wire).contains("more speed"));
            }
        }
    }
}
