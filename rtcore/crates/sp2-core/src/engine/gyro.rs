//! The moving-gyro alarm (#1617): the plate IMU's rotation against the rotation the encoders say, summed over a sliding window.
//!
//! Requirement (user 2026-12-22, #1692): alarm only on a gross disagreement, 5 deg of plate rotation over the window; the IMU misjudged a fast
//! certified move at the measured 1.875 deg (2.00 deg, no slip by the camera). A slip that turns the plate less, one stage-2 tooth (4.5 deg at
//! the crank, about 2.2 deg of plate) included, is the camera's to catch. A three-tooth slip (13.5 deg at the crank) turns it about 6.4 deg.
//! The clean held-out maximum over the same window was 1.68 deg.
//!
//! The rule: per IMU sample, `plate_rate = MOUNT * (gyro - BIAS)`; the sample's step is its trapezoid `plate_rate * dt` less the rotation the encoders'
//! forward kinematics give between the two samples' times; the alarm is the norm of that step summed over the last [`WINDOW_S`], above
//! [`THRESHOLD_DEG`]. No lag compensation, temperature model, rate term or adaptive bias: at this window the 8.5 ms gyro lag is small against the
//! threshold (the replay test pins the margin).
//!
//! The detector is blind, and never alarms, until a whole clean window has passed after: a gap between samples over [`MAX_GAP_S`], [`FREEZE_SAMPLES`]
//! bit-identical samples in a row, encoder reads it cannot interpolate or FK cannot close, a gyro range other than [`GYRO_FULL_SCALE_DPS`], and arming.
//! It is armed only while the machine is driven (`MachineState::On`); `GyroState` says which of these holds.
//!
//! Where its numbers come from: `design/imu/2026-12-21-gyro-residual/result.json`, the one source (`tests/gyro_constants.rs` pins them to it).

use crate::LEGS;
use crate::clock::ClockModel;
use crate::imu::{ImuLine, STAMP_WRAP_S};
use crate::kin::{CrankIK, DEG};

use super::state::{AGE_MAX_S, solve_fk_seeded};

/// The window the step is summed over (s).
pub const WINDOW_S: f64 = 0.5;
/// The alarm: the summed step's norm above this (deg): the user's setting (#1692), about 3x the clean held-out maximum.
pub const THRESHOLD_DEG: f64 = 5.0;
/// A gap between two samples over this (s) blinds the detector (host/sense/motionwindow.py `MAX_SAMPLE_GAP`).
pub const MAX_GAP_S: f64 = 0.025;
/// This many bit-identical samples in a row blind it (REAL samples repeat twice at most: result.json `telemetry.freeze_guard_samples`).
pub const FREEZE_SAMPLES: usize = 3;
/// A blind that outlasts a gap and its refill (two windows) is told to the host, once; a shorter one is a gap the state already says.
pub const BLIND_TELL_S: f64 = 2.0 * WINDOW_S;
/// A step of the crank-to-plate offset (`TrimState::frame`) over this (rad, any leg) in one tick is a change of the model, not a rotation of the
/// plate: the window is not comparable across it and refills. Under it the step is at most 0.4 deg of the plate against the 5 deg threshold.
pub const FRAME_STEP_RAD: f64 = 0.01;
/// The gyro's full scale the counts are read at (`imu cfg 1 1 3`, host/sense/imumount.py `RANGE`).
pub const GYRO_FULL_SCALE_DPS: u32 = 500;
/// The sensor's per-axis sensitivity (1 + error): result.json `fit.k`.
const K: [f64; 3] = [0.9384891096549328, 1.008030720844494, 1.005374504976311];
/// The gyro's constant bias in the sensor's axes (rad/s): result.json `fit.bias_dps`, fitted on the 43 fit recordings.
pub const BIAS_RAD_S: [f64; 3] = [
    5.158536314555346 * DEG,
    1.2270409223870355 * DEG,
    -1.4102007118109905 * DEG,
];
const SQRT3_2: f64 = 0.866_025_403_784_438_6;
/// Sensor axes to the plate's, gains included (row-major): the CAD's mount (`host/sense/imumount.py` `candidates(plate_frame())[FRAME]`) over
/// [`K`]. The fit turned the CAD's mount by `mount_vs_cad_deg` 0.44 (result.json), whose axis the file does not hold: not applied.
pub const MOUNT: [[f64; 3]; 3] = [
    [0.0, -0.5 / K[1], SQRT3_2 / K[2]],
    [0.0, -SQRT3_2 / K[1], -0.5 / K[2]],
    [1.0 / K[0], 0.0, 0.0],
];

const RING: usize = 512;
const PENDING: usize = 64;
/// Reads kept per leg: the STATUS stream gives one about every 1.25 ms, and a gyro sample waits for the newest read to pass its time, so the ring
/// must reach back over the latency of the ESP's lines (a few ms) with room to spare.
const READS: usize = 64;

/// What the serial thread hands the engine of the IMU's lines.
#[derive(Debug, Clone, Copy, PartialEq)]
pub enum ImuFeed {
    Sample {
        gyro: [i16; 3],
        stamp_s: f64,
        rx_link_s: f64,
    },
    GyroRange {
        dps: u32,
    },
    /// The ESP started again: the ranges it was given are gone.
    Restarted,
}

impl ImuFeed {
    /// The feed a line makes when it arrived at link time `rx_link_s` (None: the link clock was unreadable, so a sample has no time).
    pub fn of(line: ImuLine, rx_link_s: Option<f64>) -> Option<Self> {
        match line {
            ImuLine::Sample { gyro, stamp_s } => Some(Self::Sample {
                gyro,
                stamp_s,
                rx_link_s: rx_link_s?,
            }),
            ImuLine::GyroRange { dps } => Some(Self::GyroRange { dps }),
            ImuLine::Restarted => Some(Self::Restarted),
        }
    }
}

/// Why the detector cannot alarm now.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
#[repr(u8)]
pub enum Blind {
    /// A whole clean window has not yet passed (arming, or after any of the causes below ended).
    Filling = 0,
    Gap = 1,
    Frozen = 2,
    Encoders = 3,
    Range = 4,
    /// No sample has arrived for over [`MAX_GAP_S`].
    Silent = 5,
}

/// The status the telemetry carries (`code`) and the host names (`host/rtclient/protocol.py` `GYRO_STATES`).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum GyroState {
    /// Not driven: nothing is compared.
    Idle,
    Watching,
    Blind(Blind),
}

impl GyroState {
    pub fn code(self) -> u64 {
        match self {
            Self::Idle => 0,
            Self::Watching => 1,
            Self::Blind(b) => 2 + b as u64,
        }
    }
}

/// A blind the alarm has been in for [`BLIND_TELL_S`] (`GyroAlarm::last_blind`): why, since when (link time), and how long it had lasted when told.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct BlindNote {
    pub cause: Blind,
    pub since_link_s: f64,
    pub blind_s: f64,
}

/// The alarm: the window's sum (deg) and what it was judged against.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct GyroTrip {
    pub resid_deg: f64,
}

type Mat = [f64; 9];

fn mul_t(a: &Mat, b: &Mat) -> Mat {
    let mut out = [0.0; 9];
    for i in 0..3 {
        for j in 0..3 {
            out[3 * i + j] = (0..3).map(|k| a[3 * k + i] * b[3 * k + j]).sum();
        }
    }
    out
}

/// The rotation vector of `r` (rad), exact at any angle below pi.
fn rotvec(r: &Mat) -> [f64; 3] {
    let v = [
        (r[7] - r[5]) / 2.0,
        (r[2] - r[6]) / 2.0,
        (r[3] - r[1]) / 2.0,
    ];
    let s = (v[0] * v[0] + v[1] * v[1] + v[2] * v[2]).sqrt();
    let angle = s.atan2((r[0] + r[4] + r[8] - 1.0) / 2.0);
    let k = if s < 1e-12 { 1.0 } else { angle / s };
    [v[0] * k, v[1] * k, v[2] * k]
}

fn plate_rate(counts: [i16; 3]) -> [f64; 3] {
    let per_count = f64::from(GYRO_FULL_SCALE_DPS) * DEG / 32768.0;
    let g = core::array::from_fn::<f64, 3, _>(|i| f64::from(counts[i]) * per_count - BIAS_RAD_S[i]);
    core::array::from_fn(|i| MOUNT[i][0] * g[0] + MOUNT[i][1] * g[1] + MOUNT[i][2] * g[2])
}

#[derive(Debug, Clone, Copy)]
struct Prev {
    t: f64,
    att: Mat,
    rate: [f64; 3],
}

/// The window and the guards: fed one sample at a time with the plate's attitude at its time.
#[derive(Debug, Clone)]
pub struct Detector {
    steps: [(f64, [f64; 3]); RING],
    head: usize,
    len: usize,
    prev: Option<Prev>,
    chain_start: f64,
    counts: Option<[i16; 3]>,
    same: usize,
    why: Blind,
    resid_deg: f64,
}

impl Default for Detector {
    fn default() -> Self {
        Self::new()
    }
}

impl Detector {
    pub fn new() -> Self {
        Self {
            steps: [(0.0, [0.0; 3]); RING],
            head: 0,
            len: 0,
            prev: None,
            chain_start: f64::NAN,
            counts: None,
            same: 0,
            why: Blind::Filling,
            resid_deg: f64::NAN,
        }
    }

    /// Forgets the window and waits for a whole clean one, for `why`.
    pub fn blind(&mut self, why: Blind) {
        self.len = 0;
        self.prev = None;
        self.chain_start = f64::NAN;
        self.why = why;
        self.resid_deg = f64::NAN;
    }

    pub fn resid_deg(&self) -> f64 {
        self.resid_deg
    }

    /// Whether a whole clean window has passed up to the last sample.
    pub fn watching(&self) -> bool {
        self.resid_deg.is_finite()
    }

    pub fn why(&self) -> Blind {
        self.why
    }

    /// One sample: its counts, and the plate's attitude (row-major rotation) at its time `t`. Returns the alarm when the window's sum is over.
    pub fn sample(&mut self, t: f64, counts: [i16; 3], att: Mat) -> Option<GyroTrip> {
        self.same = if self.counts == Some(counts) {
            self.same + 1
        } else {
            1
        };
        self.counts = Some(counts);
        if self.same >= FREEZE_SAMPLES {
            self.blind(Blind::Frozen);
            return None;
        }
        let rate = plate_rate(counts);
        let cur = Prev { t, att, rate };
        let Some(prev) = self.prev.replace(cur) else {
            self.chain_start = t;
            return None;
        };
        let dt = t - prev.t;
        if dt <= 0.0 || dt > MAX_GAP_S {
            self.blind(Blind::Gap);
            self.prev = Some(cur);
            self.chain_start = t;
            return None;
        }
        let enc = rotvec(&mul_t(&prev.att, &att));
        let step = core::array::from_fn(|i| 0.5 * (prev.rate[i] + rate[i]) * dt - enc[i]);
        self.push(t, step)?;
        let sum = self.window_sum();
        if t - self.chain_start < WINDOW_S {
            self.resid_deg = f64::NAN;
            return None;
        }
        self.resid_deg = sum / DEG;
        (self.resid_deg > THRESHOLD_DEG).then_some(GyroTrip {
            resid_deg: self.resid_deg,
        })
    }

    fn push(&mut self, t: f64, step: [f64; 3]) -> Option<()> {
        while self.len > 0 && self.steps[self.head].0 <= t - WINDOW_S {
            self.head = (self.head + 1) % RING;
            self.len -= 1;
        }
        if self.len == RING {
            self.blind(Blind::Gap);
            return None;
        }
        self.steps[(self.head + self.len) % RING] = (t, step);
        self.len += 1;
        Some(())
    }

    fn window_sum(&self) -> f64 {
        let mut s = [0.0; 3];
        for k in 0..self.len {
            let v = self.steps[(self.head + k) % RING].1;
            for (a, b) in s.iter_mut().zip(v) {
                *a += b;
            }
        }
        (s[0] * s[0] + s[1] * s[1] + s[2] * s[2]).sqrt()
    }
}

#[derive(Debug, Clone, Copy)]
struct LegReads {
    t: [f64; READS],
    q: [f64; READS],
    n: usize,
}

enum At {
    Q(f64),
    Wait,
    Stale,
}

impl LegReads {
    fn new() -> Self {
        Self {
            t: [f64::NAN; READS],
            q: [f64::NAN; READS],
            n: 0,
        }
    }

    fn newest(&self) -> f64 {
        if self.n == 0 {
            f64::NEG_INFINITY
        } else {
            self.t[READS - 1]
        }
    }

    fn push(&mut self, t: f64, q: f64) {
        if !t.is_finite() || !q.is_finite() || t <= self.newest() {
            return;
        }
        self.t.copy_within(1.., 0);
        self.q.copy_within(1.., 0);
        self.t[READS - 1] = t;
        self.q[READS - 1] = q;
        self.n = (self.n + 1).min(READS);
    }

    fn at(&self, t: f64) -> At {
        if self.n == 0 || t > self.newest() {
            return At::Wait;
        }
        for i in (READS - self.n)..READS - 1 {
            let (a, b) = (self.t[i], self.t[i + 1]);
            if a <= t && t <= b {
                if b - a > AGE_MAX_S {
                    return At::Stale;
                }
                return At::Q(self.q[i] + (self.q[i + 1] - self.q[i]) * (t - a) / (b - a));
            }
        }
        At::Stale
    }
}

#[derive(Debug, Clone, Copy)]
struct Pending {
    t: f64,
    counts: [i16; 3],
}

/// The engine's moving-gyro alarm: the ESP's samples and the encoders' reads in, [`GyroState`] and an alarm out.
#[derive(Debug, Clone)]
pub struct GyroAlarm {
    pub(super) esp: ClockModel,
    stamp: Option<(f64, f64, f64)>,
    range_dps: Option<u32>,
    last_rx: f64,
    reads: [LegReads; LEGS],
    frame: Option<[f64; LEGS]>,
    pending: [Pending; PENDING],
    pending_head: usize,
    pending_len: usize,
    det: Detector,
    fk_guess: [f64; LEGS],
    far_t: f64,
    state: GyroState,
    /// The blind the machine has been in while driven: since when (link time), the last cause but a refill, and whether it has been told.
    episode: Option<(f64, Blind, bool)>,
    blinds: u64,
    last_blind: Option<BlindNote>,
}

impl GyroAlarm {
    /// `esp`: a clock with no sample yet, whose rise and rebase the ESP's clock is fitted by (the engine hands its link clock's).
    pub fn new(esp: ClockModel) -> Self {
        Self {
            esp,
            stamp: None,
            range_dps: None,
            last_rx: f64::NEG_INFINITY,
            reads: [LegReads::new(); LEGS],
            frame: None,
            pending: [Pending {
                t: 0.0,
                counts: [0; 3],
            }; PENDING],
            pending_head: 0,
            pending_len: 0,
            det: Detector::new(),
            fk_guess: crate::kin::ZERO_POSE,
            far_t: f64::NEG_INFINITY,
            state: GyroState::Idle,
            episode: None,
            blinds: 0,
            last_blind: None,
        }
    }

    pub fn state(&self) -> GyroState {
        self.state
    }

    pub fn resid_deg(&self) -> f64 {
        self.det.resid_deg()
    }

    /// Blinds told so far, and the last one (the daemon tells the host each, once: `advance`).
    pub fn blinds(&self) -> u64 {
        self.blinds
    }

    pub fn last_blind(&self) -> Option<BlindNote> {
        self.last_blind
    }

    /// An IMU line from the serial thread. A sample keeps the ESP's clock; it is queued for comparison only while `armed`.
    pub fn feed(&mut self, feed: ImuFeed, armed: bool) {
        let ImuFeed::Sample {
            gyro,
            stamp_s,
            rx_link_s,
        } = feed
        else {
            match feed {
                ImuFeed::GyroRange { dps } => self.range_dps = Some(dps),
                ImuFeed::Restarted => self.range_dps = None,
                ImuFeed::Sample { .. } => {}
            }
            return;
        };
        let unwrapped = match self.stamp {
            None => stamp_s,
            Some((u, s, a)) => {
                let wraps = (((rx_link_s - a) - (stamp_s - s)) / STAMP_WRAP_S).round();
                u + (stamp_s - s) + STAMP_WRAP_S * wraps
            }
        };
        self.stamp = Some((unwrapped, stamp_s, rx_link_s));
        self.last_rx = rx_link_s;
        self.esp.sample(rx_link_s, unwrapped, None);
        if !armed {
            return;
        }
        if self.range_dps != Some(GYRO_FULL_SCALE_DPS) {
            self.det.blind(Blind::Range);
            return;
        }
        if self.pending_len == PENDING {
            self.pending_head = (self.pending_head + 1) % PENDING;
            self.pending_len -= 1;
            self.det.blind(Blind::Gap);
        }
        let at = (self.pending_head + self.pending_len) % PENDING;
        self.pending[at] = Pending {
            t: self.esp.host(unwrapped),
            counts: gyro,
        };
        self.pending_len += 1;
    }

    /// The offset from the encoders' read to the plate's crank angle, once a tick: a step of it (a new zero error taken in while driven) is no
    /// rotation of the plate, so the detector refills instead of summing it.
    pub fn frame(&mut self, offset: &[f64; LEGS]) {
        if let Some(prev) = self.frame
            && prev
                .iter()
                .zip(offset)
                .any(|(a, b)| (a - b).abs() > FRAME_STEP_RAD)
        {
            self.pending_len = 0;
            self.det.blind(Blind::Filling);
        }
        self.frame = Some(*offset);
    }

    /// The encoders' reads (link time of each, crank angle rad): each leg's new ones.
    pub fn reads(&mut self, t: &[f64; LEGS], q: &[f64; LEGS]) {
        for i in 0..LEGS {
            self.reads[i].push(t[i], q[i]);
        }
    }

    /// Leaves the driven state: nothing is compared until the machine is driven again, and then a whole clean window must pass.
    pub fn disarm(&mut self) {
        self.pending_len = 0;
        self.det = Detector::new();
        self.state = GyroState::Idle;
        self.episode = None;
        self.frame = None;
    }

    /// One tick at link time `now`: compares the queued samples with the encoders' attitude. Returns the alarm.
    pub fn advance(&mut self, ik: &CrankIK, now: f64, armed: bool) -> Option<GyroTrip> {
        if !armed {
            if self.state != GyroState::Idle {
                self.disarm();
            }
            return None;
        }
        let mut trip = None;
        while self.pending_len > 0 && trip.is_none() {
            let head = self.pending[self.pending_head];
            let mut q = [0.0; LEGS];
            let mut wait = false;
            let mut stale = false;
            for (leg, slot) in self.reads.iter().zip(q.iter_mut()) {
                match leg.at(head.t) {
                    At::Q(v) => *slot = v,
                    At::Wait => wait = true,
                    At::Stale => stale = true,
                }
            }
            if stale || (wait && now - head.t > AGE_MAX_S) {
                self.pending_len = 0;
                self.det.blind(Blind::Encoders);
                break;
            }
            if wait {
                break;
            }
            self.pending_head = (self.pending_head + 1) % PENDING;
            self.pending_len -= 1;
            let Some(pose) = solve_fk_seeded(ik, head.t, &q, &mut self.fk_guess, &mut self.far_t)
            else {
                self.det.blind(Blind::Encoders);
                continue;
            };
            let att = crate::kin::rpy_matrix(pose[3], pose[4], pose[5]);
            trip = self.det.sample(head.t, head.counts, att);
        }
        self.state = if self.range_dps != Some(GYRO_FULL_SCALE_DPS) {
            GyroState::Blind(Blind::Range)
        } else if now - self.last_rx > MAX_GAP_S {
            GyroState::Blind(Blind::Silent)
        } else if self.det.watching() {
            GyroState::Watching
        } else {
            GyroState::Blind(self.det.why())
        };
        self.track_blind(now);
        trip
    }

    /// Counts a blind that lasts [`BLIND_TELL_S`] once, with the cause that is not the refill after it (a window filling follows every other cause).
    fn track_blind(&mut self, now: f64) {
        let GyroState::Blind(why) = self.state else {
            self.episode = None;
            return;
        };
        let (since, cause, told) = self.episode.get_or_insert((now, why, false));
        if why != Blind::Filling {
            *cause = why;
        }
        if !*told && now - *since >= BLIND_TELL_S {
            *told = true;
            self.blinds += 1;
            self.last_blind = Some(BlindNote {
                cause: *cause,
                since_link_s: *since,
                blind_s: now - *since,
            });
        }
    }
}

#[cfg(test)]
#[allow(clippy::unwrap_used, clippy::expect_used)]
mod tests {
    use super::*;

    const EYE: Mat = [1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0];
    const DT: f64 = 0.005;

    fn inverse(m: &[[f64; 3]; 3]) -> [[f64; 3]; 3] {
        let c = |r: usize, k: usize| {
            m[(r + 1) % 3][(k + 1) % 3] * m[(r + 2) % 3][(k + 2) % 3]
                - m[(r + 1) % 3][(k + 2) % 3] * m[(r + 2) % 3][(k + 1) % 3]
        };
        let det = m[0][0] * c(0, 0) + m[0][1] * c(0, 1) + m[0][2] * c(0, 2);
        core::array::from_fn(|i| core::array::from_fn(|j| c(j, i) / det))
    }

    /// The counts a plate turning at `rate` (rad/s) reads, bias included.
    fn counts(rate: [f64; 3]) -> [i16; 3] {
        let back = inverse(&MOUNT);
        let per_count = f64::from(GYRO_FULL_SCALE_DPS) * DEG / 32768.0;
        core::array::from_fn(|i| {
            let g: f64 = (0..3).map(|k| back[i][k] * rate[k]).sum::<f64>() + BIAS_RAD_S[i];
            (g / per_count).round() as i16
        })
    }

    /// Feeds `det` samples from `from` for `secs` at 200 Hz while the encoders see no rotation and the gyro reads `rate_dps` about x; the sample's
    /// counts alternate by one so no three are alike. Returns the first alarm's time.
    fn run(det: &mut Detector, from: f64, secs: f64, rate_dps: f64) -> Option<f64> {
        let n = (secs / DT).round() as usize;
        for k in 0..n {
            let t = from + k as f64 * DT;
            let mut c = counts([rate_dps * DEG, 0.0, 0.0]);
            c[1] += (k % 2) as i16;
            if det.sample(t, c, EYE).is_some() {
                return Some(t);
            }
        }
        None
    }

    #[test]
    fn a_residual_over_the_threshold_alarms_when_the_window_is_whole_and_not_before() {
        let mut det = Detector::new();
        let at = run(&mut det, 0.0, 2.0, 2.0 * THRESHOLD_DEG / WINDOW_S).expect("alarm");
        assert!((WINDOW_S..WINDOW_S + 2.0 * DT).contains(&at), "{at}");
        assert!(det.resid_deg() > THRESHOLD_DEG);
    }

    #[test]
    fn a_residual_under_the_threshold_never_alarms() {
        let mut det = Detector::new();
        assert_eq!(
            run(&mut det, 0.0, 5.0, 0.9 * THRESHOLD_DEG / WINDOW_S),
            None
        );
        let r = det.resid_deg();
        assert!((r - 0.9 * THRESHOLD_DEG).abs() < 0.02, "{r}");
        assert!(det.watching());
    }

    #[test]
    fn a_still_gyro_at_the_constant_bias_has_no_residual() {
        let mut det = Detector::new();
        assert_eq!(run(&mut det, 0.0, 3.0, 0.0), None);
        assert!(det.resid_deg() < 0.05, "{}", det.resid_deg());
    }

    #[test]
    fn a_gap_over_the_limit_blinds_until_a_whole_clean_window_has_passed() {
        let mut det = Detector::new();
        let rate = 2.0 * THRESHOLD_DEG / WINDOW_S;
        assert_eq!(run(&mut det, 0.0, 0.3, rate), None);
        let resume = 0.3 + MAX_GAP_S + DT;
        let at = run(&mut det, resume, 2.0, rate).expect("alarm after the window refills");
        assert!(
            at >= resume + WINDOW_S,
            "alarmed at {at} inside the blind window"
        );
        assert_eq!(det.why(), Blind::Gap);
    }

    #[test]
    fn a_gap_just_under_the_limit_is_not_a_gap() {
        let mut det = Detector::new();
        let rate = 2.0 * THRESHOLD_DEG / WINDOW_S;
        assert_eq!(run(&mut det, 0.0, 0.3, rate), None);
        let at = run(&mut det, 0.3 - DT + MAX_GAP_S - 1e-3, 2.0, rate).expect("alarm");
        assert!(at < WINDOW_S + 0.05, "{at}");
    }

    #[test]
    fn bit_identical_samples_blind_it_at_the_third() {
        let mut det = Detector::new();
        let c = counts([0.0; 3]);
        assert!(det.sample(0.0, c, EYE).is_none());
        det.sample(DT, c, EYE);
        det.sample(2.0 * DT, [c[0] + 1, c[1], c[2]], EYE);
        assert_eq!(det.why(), Blind::Filling);
        det.sample(3.0 * DT, [c[0] + 1, c[1], c[2]], EYE);
        let third = det.sample(4.0 * DT, [c[0] + 1, c[1], c[2]], EYE);
        assert_eq!((third, det.why()), (None, Blind::Frozen));
        assert!(!det.watching());
    }

    #[test]
    fn a_frozen_stream_never_alarms_on_what_it_last_said() {
        let mut det = Detector::new();
        let c = counts([2.0 * THRESHOLD_DEG * DEG / WINDOW_S, 0.0, 0.0]);
        let alarmed = (0..400).any(|k| det.sample(k as f64 * DT, c, EYE).is_some());
        assert!(!alarmed);
        assert_eq!(det.why(), Blind::Frozen);
    }

    #[test]
    fn the_encoders_rotation_is_taken_out_of_the_gyros() {
        let rate = 40.0 * DEG;
        let mut det = Detector::new();
        let mut alarmed = false;
        for k in 0..400 {
            let t = k as f64 * DT;
            let a = rate * t;
            let att = [a.cos(), -a.sin(), 0.0, a.sin(), a.cos(), 0.0, 0.0, 0.0, 1.0];
            let mut c = counts([0.0, 0.0, rate]);
            c[0] += (k % 2) as i16;
            alarmed |= det.sample(t, c, att).is_some();
        }
        assert!(!alarmed && det.resid_deg() < 0.1, "{}", det.resid_deg());
    }

    #[test]
    fn the_status_codes_name_each_state_once() {
        let blinds = [
            Blind::Filling,
            Blind::Gap,
            Blind::Frozen,
            Blind::Encoders,
            Blind::Range,
            Blind::Silent,
        ];
        let mut codes = vec![GyroState::Idle.code(), GyroState::Watching.code()];
        codes.extend(blinds.map(|b| GyroState::Blind(b).code()));
        assert_eq!(codes, (0..8).collect::<Vec<u64>>());
    }
}
