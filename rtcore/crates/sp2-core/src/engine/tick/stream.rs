//! The pose stream (`super`): which certificate the stream in hand has, and the filter's tick along it. The filter runs in the tube's coordinates
//! (`Tube::coords`), the engine's `setpoint` and the stream's targets are poses: the two meet here and in the brake.
//!
//! What ends a region. The host names the cone once per motion (`EngineCmd::StreamRegion`, from `resume_motion`), and a balance keeps the ball, the
//! level and the home it was started with, so another ball or level is another motion, whose own word replaces this one. A Stop, a Hold, a planned move,
//! a lost link or a host stall ends it with its stream. A host that died says nothing: its last target expires, the filter brakes, and the word is
//! void `REGION_IDLE_S` after that target's expiry, whoever streams next: a balance that itself goes on after such a gap has lost its region too, and is
//! aimed along the chain from there (#1903). An emergency stop or a guard trip does not end the region; only that clock does.

use super::*;
use crate::engine::region::TiltRegion;

/// How long the host's word for a stream's region holds without a target of that stream (s): as long as the host waits for the answer to it
/// (`host/rtclient/machine.py` `resume_motion`), so a word whose stream never came, or came to an end unsaid, certifies nothing after.
pub(super) const REGION_IDLE_S: f64 = 1.0;

/// What the engine keeps of the host's stream beside the mode.
#[derive(Debug, Clone, Default)]
pub(super) struct Stream {
    /// The cone it is certified for, and the link time that holds to without a target (`REGION_IDLE_S`).
    pub(super) region: Option<(TiltRegion, f64)>,
    /// Link time (s) of the tick that took its latest target.
    rx_s: f64,
    /// Its latest target outlived its TTL, and how many streams' did since the engine was made (#1876).
    pub(super) expired: bool,
    pub(super) expiries: u64,
}

impl ControlEngine {
    /// A target of a stream was accepted, good until `expires_at`: the filter and the tube start with the stream, and take the region it is certified
    /// for, with the crank gains, budget and speed that go with it. A stream that starts while the last is still under way (no hold between) takes them
    /// where the filter stands still at the end of the chain: there the coordinates change with no speed to convert. Until then it is aimed along the
    /// chain, at the gains the last stream had: they are proved at the pose of every step (`crank_check.rs`), on the cone or off it.
    pub(super) fn take_stream(&mut self, expires_at: f64) {
        self.stream.expired = false;
        // the daemon observes a tick's link time before it applies that tick's commands (`observe_clock`)
        self.stream.rx_s = self.last_t;
        self.stream.region = self
            .stream
            .region
            .filter(|(_, until)| self.last_t <= *until)
            .map(|(region, _)| (region, expires_at + REGION_IDLE_S));
        let region = self.stream.region.map(|(region, _)| region);
        let under_way = matches!(
            self.mode,
            ControlMode::PoseStream { .. } | ControlMode::PoseBrake
        );
        if !under_way
            || (region != self.tube.region()
                && !self.pose_filter.is_moving()
                && self.tube.caught_up())
        {
            self.tube.enter(&self.setpoint, region);
            self.pose_filter.reset(self.tube.coords(&self.setpoint));
            self.pose_filter
                .follow_with(region.and_then(|r| r.gains(&self.ik)));
        } else {
            self.tube.certify(region);
        }
    }

    /// One tick toward `target`: the filter is aimed along the tube of what is certified, not at the latest target (`Tube::aim`). Past `expires_at` it
    /// is braked instead.
    pub(super) fn follow_stream(
        &mut self,
        link_t: f64,
        target: &[f64; LEGS],
        expires_at: f64,
    ) -> [f64; LEGS] {
        if !expires_at.is_finite() || link_t > expires_at {
            self.stream.expiries += u64::from(!self.stream.expired);
            self.stream.expired = true;
            return self.brake_pose_stream();
        }
        let dt = self.filter_dt();
        let aim = self
            .tube
            .aim(&self.pose_filter, dt, target, self.stream.rx_s);
        let x = self
            .tube
            .with_map(&self.ik, |map| self.pose_filter.step_with(&aim, dt, map));
        self.command_filtered(&x)
    }

    /// `TickOutput::aim_age_s`.
    pub(super) fn aim_age_s(&self) -> f64 {
        let followed = self.stream.expired || matches!(self.mode, ControlMode::PoseStream { .. });
        if self.state == MachineState::On && followed {
            self.tube.aim_age_s(self.last_t)
        } else {
            f64::NAN
        }
    }

    /// Commands the filter's `x`; where it is out of reach the filter starts again, at rest, from the pose still held.
    pub(super) fn command_filtered(&mut self, x: &[f64; LEGS]) -> [f64; LEGS] {
        let q = self.command_pose(self.tube.pose(x));
        if self.unreachable {
            self.pose_filter.reset(self.tube.coords(&self.setpoint));
            self.tube.reset(&self.setpoint);
        }
        let commanded = self.setpoint;
        self.observe_tube(&commanded);
        q
    }
}
