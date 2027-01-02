//! What the engine keeps of the Stewart beside its command: the FK seed, the certified stream's region and tube, the backlash model and the gyro
//! alarm. A stream's filter runs in the tube's coordinates (`Tube::coords`); the engine's `setpoint` and the stream's targets are poses.

use crate::AXES;
use crate::ZERO_POSE;
use crate::clock::ClockModel;
use crate::engine::pose_filter::PoseFilter;
use crate::engine::{BlindNote, GyroState, TubeExit};
use crate::safety::GuardTrip;

use super::gyro::{GyroAlarm, ImuFeed, THRESHOLD_DEG, WINDOW_S};
use super::kin::{CrankIK, DEFAULT_FK_ITERS, DEFAULT_FK_TOL, LashIK};
use super::region::TiltRegion;
use super::tube::Tube;

pub const FAR_S: f64 = 0.25;
pub const FK_SEEDS: [[f64; AXES]; 4] = [
    [0.0, 0.0, 40.0, 0.0, 0.0, 0.0],
    [0.0, 0.0, 80.0, 0.0, 0.0, 0.0],
    [0.0, 0.0, 120.0, 0.0, 0.0, 0.0],
    [0.0, 0.0, 138.0, 0.0, 0.0, 0.0],
];

/// Multi-seed forward kinematics fallback (matches `host/session/host.py` + `rigdata.py` FK_SEEDS).
pub fn solve_fk_seeded(
    ik: &CrankIK,
    t: f64,
    q: &[f64; AXES],
    fk_guess: &mut [f64; AXES],
    far_t: &mut f64,
) -> Option<[f64; AXES]> {
    if !q.iter().all(|v| v.is_finite()) {
        return None;
    }
    if let Ok(p) = ik.forward(q, fk_guess, DEFAULT_FK_TOL, DEFAULT_FK_ITERS) {
        *fk_guess = p;
        return Some(p);
    }
    if let Ok(p) = ik.forward(q, &ZERO_POSE, DEFAULT_FK_TOL, DEFAULT_FK_ITERS) {
        *fk_guess = p;
        return Some(p);
    }
    if t - *far_t >= FAR_S {
        *far_t = t;
        for seed in &FK_SEEDS {
            if let Ok(p) = ik.forward(q, seed, DEFAULT_FK_TOL, DEFAULT_FK_ITERS) {
                *fk_guess = p;
                return Some(p);
            }
        }
    }
    None
}

pub struct Plant {
    pub lash: Option<LashIK>,
    pub(crate) fk_guess: [f64; AXES],
    pub(crate) far_t: f64,
    /// The cone the host's stream is certified for.
    region: Option<TiltRegion>,
    /// The chain of certified stream targets the pose filter moves along, and what is counted on it (`tube.rs`, #1539).
    pub(crate) tube: Tube,
    /// Where the last excursion of the filter from that chain began.
    tube_exit: Option<TubeExit>,
    /// The moving-gyro alarm (`gyro.rs`, #1617).
    pub(crate) gyro: GyroAlarm,
}

impl Plant {
    pub(crate) fn new(lash: Option<LashIK>, clock: ClockModel) -> Self {
        Self {
            lash,
            fk_guess: ZERO_POSE,
            far_t: f64::NEG_INFINITY,
            region: None,
            tube: Tube::new(),
            tube_exit: None,
            gyro: GyroAlarm::new(clock),
        }
    }

    /// FK of `q` seeded from the last solvable cranks.
    pub(crate) fn solve_fk(
        &mut self,
        ik: &CrankIK,
        t: f64,
        q: &[f64; AXES],
    ) -> Option<[f64; AXES]> {
        solve_fk_seeded(ik, t, q, &mut self.fk_guess, &mut self.far_t)
    }

    /// The trim's backlash offset at `setpoint` (`TrimState::update`).
    pub(crate) fn lash_offset(&self, setpoint: &[f64; AXES]) -> Option<Option<[f64; AXES]>> {
        self.lash.as_ref().map(|l| l.offset(setpoint, None).ok())
    }

    /// An IMU line from the serial thread (`gyro.rs`).
    pub(crate) fn feed_imu(&mut self, feed: ImuFeed, on: bool) {
        self.gyro.feed(feed, on);
    }

    pub(crate) fn set_region(&mut self, region: Option<TiltRegion>) {
        self.region = region;
    }

    pub(crate) fn end_region(&mut self) {
        self.region = None;
    }

    /// A stream's target was taken: the filter and the tube start with the stream, and take the region it is certified for, with the crank gains,
    /// budget and speed that go with it. A stream that starts while the last is still under way (no hold between) takes them where the filter stands still
    /// at the end of the chain: there the coordinates change with no speed to convert. Until then it is aimed along the chain, at the gains the last stream
    /// had: they are proved at the pose of every step (`crank_check.rs`), on the cone or off it.
    pub(crate) fn enter_stream(
        &mut self,
        ik: &CrankIK,
        filter: &mut PoseFilter,
        setpoint: &[f64; AXES],
        under_way: bool,
    ) {
        let region = self.region;
        if !under_way
            || (region != self.tube.region() && !filter.is_moving() && self.tube.caught_up())
        {
            self.tube.enter(setpoint, region);
            filter.reset(self.tube.coords(setpoint));
            filter.follow_with(region.and_then(|r| r.gains(ik)));
        } else {
            self.tube.certify(region);
        }
    }

    /// The filter's step toward `target`: aimed along the tube of what is certified, not at the latest target (`Tube::aim`).
    pub(crate) fn stream_step(
        &mut self,
        ik: &CrankIK,
        filter: &mut PoseFilter,
        dt: f64,
        target: &[f64; AXES],
        rx_s: f64,
    ) -> [f64; AXES] {
        let aim = self.tube.aim(filter, dt, target, rx_s);
        self.tube
            .with_map(ik, |map| filter.step_with(&aim, dt, map))
    }

    /// The filter's braking step, and whether it has stopped.
    pub(crate) fn stream_brake(
        &mut self,
        ik: &CrankIK,
        filter: &mut PoseFilter,
        dt: f64,
    ) -> ([f64; AXES], bool) {
        self.tube.with_map(ik, |map| filter.brake_with(dt, map))
    }

    pub(crate) fn coords(&self, pose: &[f64; AXES]) -> [f64; AXES] {
        self.tube.coords(pose)
    }

    pub(crate) fn pose_of(&self, coords: &[f64; AXES]) -> [f64; AXES] {
        self.tube.pose(coords)
    }

    pub(crate) fn reset_stream(&mut self, pose: &[f64; AXES]) {
        self.tube.reset(pose);
    }

    /// Counts the commanded pose (the setpoint: on an unreachable pose, the one still held) against the tube of certified targets
    /// (`Tube::observe`), and keeps where an excursion began.
    pub(crate) fn observe(&mut self, pose: &[f64; AXES]) {
        if let Some(exit) = self.tube.observe(pose) {
            self.tube_exit = Some(exit);
        }
    }

    pub(crate) fn aim_age_s(&self, now: f64) -> f64 {
        self.tube.aim_age_s(now)
    }

    pub(crate) fn tube_exits(&self) -> u64 {
        self.tube.exits()
    }

    pub(crate) fn tube_streaks(&self) -> u64 {
        self.tube.streaks()
    }

    pub(crate) fn tube_exit(&self) -> Option<TubeExit> {
        self.tube_exit
    }

    pub(crate) fn tube_overflow(&self) -> u64 {
        self.tube.overflow()
    }

    pub(crate) fn watch_frame(&mut self, offset: &[f64; AXES]) {
        self.gyro.frame(offset);
    }

    pub(crate) fn watch_reads(&mut self, t: &[f64; AXES], q: &[f64; AXES]) {
        self.gyro.reads(t, q);
    }

    pub(crate) fn watch_advance(
        &mut self,
        ik: &CrankIK,
        now: f64,
        armed: bool,
    ) -> Option<GuardTrip> {
        self.gyro
            .advance(ik, now, armed)
            .map(|g| GuardTrip::GyroResidual {
                resid_deg: g.resid_deg,
                window_s: WINDOW_S,
                threshold_deg: THRESHOLD_DEG,
            })
    }

    pub(crate) fn disarm(&mut self) {
        self.gyro.disarm();
    }

    pub(crate) fn gyro_resid_deg(&self) -> f64 {
        self.gyro.resid_deg()
    }

    pub(crate) fn gyro_state(&self) -> GyroState {
        self.gyro.state()
    }

    pub(crate) fn gyro_blinds(&self) -> u64 {
        self.gyro.blinds()
    }

    pub(crate) fn gyro_blind(&self) -> Option<BlindNote> {
        self.gyro.last_blind()
    }
}
