//! What the engine asks of a machine beside its command (`machine`): on the gimbal the stream's filter runs on the pose itself and nothing
//! watches beside the guards.

use crate::AXES;
use crate::clock::ClockModel;
use crate::engine::pose_filter::PoseFilter;
use crate::engine::{BlindNote, GyroState, TubeExit};
use crate::safety::GuardTrip;

use super::Kinematics;

/// No backlash model.
#[derive(Debug, Clone, Copy, PartialEq)]
pub enum Lash {}

/// No region.
#[derive(Debug, Clone, Copy, PartialEq)]
pub enum Region {}

impl Region {
    pub fn new(_home: [f64; 3], _pivot: [f64; 3], _cap_deg: f64) -> Option<Self> {
        None
    }
}

/// No IMU.
#[derive(Debug, Clone, Copy, PartialEq)]
pub enum ImuFeed {}

impl ImuFeed {
    pub fn read(_text: &str, _rx_link_s: Option<f64>) -> Option<Self> {
        None
    }
}

#[derive(Debug, Default)]
pub struct Plant;

impl Plant {
    pub(crate) fn new(_lash: Option<Lash>, _clock: ClockModel) -> Self {
        Self
    }

    pub(crate) fn set_region(&mut self, _region: Option<Region>) {}

    pub(crate) fn feed_imu(&mut self, feed: ImuFeed, _on: bool) {
        match feed {}
    }

    pub(crate) fn solve_fk(
        &mut self,
        ik: &Kinematics,
        _t: f64,
        q: &[f64; AXES],
    ) -> Option<[f64; AXES]> {
        ik.forward(q, q, 0.0, 0).ok()
    }

    pub(crate) fn lash_offset(&self, _setpoint: &[f64; AXES]) -> Option<Option<[f64; AXES]>> {
        None
    }

    pub(crate) fn end_region(&mut self) {}

    /// A stream that starts from rest starts the filter where the command stands; one still under way goes on from its motion.
    pub(crate) fn enter_stream(
        &mut self,
        _ik: &Kinematics,
        filter: &mut PoseFilter,
        setpoint: &[f64; AXES],
        under_way: bool,
    ) {
        if !under_way {
            filter.reset(*setpoint);
        }
    }

    pub(crate) fn stream_step(
        &mut self,
        _ik: &Kinematics,
        filter: &mut PoseFilter,
        dt: f64,
        target: &[f64; AXES],
        _rx_s: f64,
    ) -> [f64; AXES] {
        filter.step(target, dt)
    }

    pub(crate) fn stream_brake(
        &mut self,
        _ik: &Kinematics,
        filter: &mut PoseFilter,
        dt: f64,
    ) -> ([f64; AXES], bool) {
        filter.brake(dt)
    }

    pub(crate) fn coords(&self, pose: &[f64; AXES]) -> [f64; AXES] {
        *pose
    }

    pub(crate) fn pose_of(&self, coords: &[f64; AXES]) -> [f64; AXES] {
        *coords
    }

    // The telemetry's fields for a tube and a gyro alarm: none, idle.
    pub(crate) fn reset_stream(&mut self, _pose: &[f64; AXES]) {}

    pub(crate) fn observe(&mut self, _pose: &[f64; AXES]) {}

    pub(crate) fn aim_age_s(&self, _now: f64) -> f64 {
        f64::NAN
    }

    pub(crate) fn tube_exits(&self) -> u64 {
        0
    }

    pub(crate) fn tube_streaks(&self) -> u64 {
        0
    }

    pub(crate) fn tube_exit(&self) -> Option<TubeExit> {
        None
    }

    pub(crate) fn tube_overflow(&self) -> u64 {
        0
    }

    pub(crate) fn watch_frame(&mut self, _offset: &[f64; AXES]) {}

    pub(crate) fn watch_reads(&mut self, _t: &[f64; AXES], _q: &[f64; AXES]) {}

    pub(crate) fn watch_advance(
        &mut self,
        _ik: &Kinematics,
        _now: f64,
        _armed: bool,
    ) -> Option<GuardTrip> {
        None
    }

    pub(crate) fn disarm(&mut self) {}

    pub(crate) fn gyro_resid_deg(&self) -> f64 {
        f64::NAN
    }

    pub(crate) fn gyro_state(&self) -> GyroState {
        GyroState::Idle
    }

    pub(crate) fn gyro_blinds(&self) -> u64 {
        0
    }

    pub(crate) fn gyro_blind(&self) -> Option<BlindNote> {
        None
    }
}
