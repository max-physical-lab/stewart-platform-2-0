//! End-to-end integration test for the 3-thread `sp2-daemon` over a real
//! POSIX pty (simulating a G474 board at 800 Hz) and a real Unix domain socket.
#![allow(clippy::unwrap_used, clippy::expect_used)]

use std::f64::consts::TAU;
use std::ffi::CStr;
use std::fs;
use std::os::fd::RawFd;
use std::sync::{Arc, Mutex};

use sp2_core::AXES;
use sp2_core::machine::stewart::kin::{CrankIK, LegGeom};
use sp2_daemon::link_clock::monotonic_s;

#[path = "harness/board.rs"]
mod board;
#[path = "harness/client.rs"]
mod client;
#[path = "harness/raw_daemon.rs"]
mod raw_daemon;
#[path = "harness/turn.rs"]
mod turn;

pub(super) use board::{Saw, probe_answer, spawn_status_board};
pub(super) use client::{
    CONNECT_BUDGET, await_event, await_json_event, await_link_up, connect_when_listening,
    events_for, read_ipc_frame, stalls_of, try_connect_until,
};
pub(super) use raw_daemon::{
    raw_base_in, raw_test_dir, start_raw_logged_daemon, start_raw_logged_daemon_finite,
    start_raw_logged_daemon_rotating,
};
pub(super) use turn::{CHILDREN, daemon_turn};

pub(super) fn symmetric_ik() -> CrankIK {
    let (center, legs) = symmetric_legs();
    CrankIK::new(center, legs)
}

/// The rig's platform centre and leg geometry, shared by the in-process
/// harness and the rig file the binary reads.
pub(super) fn symmetric_legs() -> ([f64; 3], [LegGeom; AXES]) {
    let center = [0.0, 0.0, 180.0];
    let r_base = 135.0;
    let r_plate = 110.0;
    let crank = 80.0;
    let mut legs = [LegGeom {
        upper: [0.0; 3],
        pivot: [0.0; 3],
        e1: [1.0, 0.0, 0.0],
        e2: [0.0, 0.0, 1.0],
        w: [0.0, 1.0, 0.0],
        c: crank,
        rod: 180.0,
    }; AXES];
    for (i, slot) in legs.iter_mut().enumerate() {
        let pair = (i / 2) as f64;
        let sign = if i % 2 == 0 { 1.0 } else { -1.0 };
        let base_ang = pair * (TAU / 3.0) + sign * 0.25;
        let plate_ang = pair * (TAU / 3.0) + sign * 0.18;
        let pivot = [r_base * base_ang.cos(), r_base * base_ang.sin(), 0.0];
        let upper = [r_plate * plate_ang.cos(), r_plate * plate_ang.sin(), 180.0];
        let w = [base_ang.cos(), base_ang.sin(), 0.0];
        let e1 = [-base_ang.sin() * sign, base_ang.cos() * sign, 0.0];
        let e2 = [0.0, 0.0, 1.0];
        let lower = [
            pivot[0] + crank * e1[0],
            pivot[1] + crank * e1[1],
            pivot[2] + crank * e1[2],
        ];
        let rod = ((upper[0] - lower[0]).powi(2)
            + (upper[1] - lower[1]).powi(2)
            + (upper[2] - lower[2]).powi(2))
        .sqrt();
        *slot = LegGeom {
            upper,
            pivot,
            e1,
            e2,
            w,
            c: crank,
            rod,
        };
    }
    (center, legs)
}

/// `rig.json` for the binary: each leg's joint axis, crank and upper point, in
/// the schema `rig.rs` reads (identity mount, so the points are base-frame).
pub(super) fn symmetric_rig_json() -> String {
    let (center, legs) = symmetric_legs();
    let legs: Vec<serde_json::Value> = legs
        .iter()
        .map(|g| {
            let lower = [
                g.pivot[0] + g.c * g.e1[0],
                g.pivot[1] + g.c * g.e1[1],
                g.pivot[2] + g.c * g.e1[2],
            ];
            serde_json::json!({
                "joints": [{ "point": g.pivot, "dir": g.w }],
                "lower": lower,
                "upper": g.upper,
                "mount": { "R": [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]], "t": [0.0, 0.0, 0.0] },
            })
        })
        .collect();
    serde_json::json!({ "platform": { "center": center }, "legs": legs }).to_string()
}

pub(super) fn open_pty() -> (RawFd, String) {
    let mut master: libc::c_int = -1;
    let mut slave: libc::c_int = -1;
    let mut name_buf = [0 as libc::c_char; 256];
    // SAFETY: POSIX openpty with valid output buffers.
    let rc = unsafe {
        libc::openpty(
            &mut master,
            &mut slave,
            name_buf.as_mut_ptr(),
            std::ptr::null_mut(),
            std::ptr::null_mut(),
        )
    };
    assert_eq!(rc, 0, "openpty failed");
    // Close our slave handle; sp2-daemon will open the slave path directly.
    unsafe {
        libc::close(slave);
        let flags = libc::fcntl(master, libc::F_GETFL);
        libc::fcntl(master, libc::F_SETFL, flags | libc::O_NONBLOCK);
        let mut tio: libc::termios = std::mem::zeroed();
        if libc::tcgetattr(master, &mut tio) == 0 {
            libc::cfmakeraw(&mut tio);
            libc::tcsetattr(master, libc::TCSANOW, &tio);
        }
    }
    let name = unsafe { CStr::from_ptr(name_buf.as_ptr()) }
        .to_str()
        .unwrap()
        .to_string();
    (master, name)
}

/// The host's link clock file as an emulator's host writes it (hwc/motor/clock.py: segment [version, link0, wall0, scale], progress,
/// capacity; 12 native float64s, written under the file's flock), and its link time as the board reads it.
#[derive(Clone)]
pub(super) struct ClockFile {
    pub(super) path: std::path::PathBuf,
    segment: Arc<Mutex<[f64; 3]>>,
}

impl ClockFile {
    /// A file whose link time is `link0` now and runs at `scale`.
    pub(super) fn new(path: std::path::PathBuf, link0: f64, scale: f64) -> Self {
        let file = Self {
            path,
            segment: Arc::new(Mutex::new([link0, monotonic_s(), scale])),
        };
        file.write([link0, monotonic_s(), scale]);
        file
    }

    pub(super) fn now(&self) -> f64 {
        let [link0, wall0, scale] = *self.segment.lock().unwrap();
        link0 + (monotonic_s() - wall0) * scale
    }

    /// Link time goes on at `scale` from where it is (0: held), as hwc/motor/clock.py `set_scale` writes it.
    pub(super) fn set_scale(&self, scale: f64) {
        let mut segment = self.segment.lock().unwrap();
        let wall = monotonic_s();
        let link = segment[0] + (wall - segment[1]) * segment[2];
        *segment = [link, wall, scale];
        self.write(*segment);
    }

    pub(super) fn write(&self, [link0, wall0, scale]: [f64; 3]) {
        use std::os::fd::AsRawFd;
        use std::os::unix::fs::FileExt;
        let mut values = [0.0_f64; 12];
        values[..4].copy_from_slice(&[1.0, link0, wall0, scale]);
        let bytes: Vec<u8> = values.iter().flat_map(|v| v.to_ne_bytes()).collect();
        let file = fs::OpenOptions::new()
            .create(true)
            .truncate(false)
            .read(true)
            .write(true)
            .open(&self.path)
            .unwrap();
        // SAFETY: flock on a descriptor this function owns; the daemon reads the file under the same lock.
        unsafe { libc::flock(file.as_raw_fd(), libc::LOCK_EX) };
        file.write_all_at(&bytes, 0).unwrap();
        unsafe { libc::flock(file.as_raw_fd(), libc::LOCK_UN) };
    }
}
