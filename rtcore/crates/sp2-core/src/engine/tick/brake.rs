//! The crank brake and the trajectory-start checks (`super`, #1684): discarding a commanded
//! velocity or starting away from the commanded cranks steps the sent command in one tick, so
//! both are judged here, in sent cranks, before the mode that would take them is entered. The
//! small helpers the brake's ticks share with `step()` (the raw-velocity tracker, the filter
//! step span) live here too.

use super::*;

impl ControlEngine {
    /// Whether the velocity the last tick commanded is small enough that a rest-start plan's first
    /// tick discarding it reads at most `A_G` on every leg (`|v|/DT <= A_G`): what a start from a
    /// moving stream or trajectory must satisfy besides position continuity, or the discard itself
    /// steps the sent command by `v*DT` in one tick.
    pub fn commanded_at_rest(&self) -> bool {
        let v_max = A_G.to_radians() / self.rate_hz;
        self.raw_vel.iter().all(|v| v.abs() <= v_max)
    }

    /// The cranks the last tick sent (raw `q` less the live trim): what a new command must
    /// continue from, and what the measured cranks of a resting machine agree with.
    fn sent_cranks_now(&self) -> [f64; AXES] {
        match self.trim.cur {
            Some(cur) => core::array::from_fn(|i| self.q[i] - cur[i]),
            None => self.q,
        }
    }

    /// Whether the staged trajectory's first point continues the cranks last sent: its IK,
    /// less the live trim the first tick will send it under, within one tick's accel-guard
    /// step (`A_G` over `DT`-squared) of them on every leg. A first point farther away steps
    /// the sent command by the gap in one tick. The host plans from its own pose estimate,
    /// but only this check sees the command the brake actually left behind.
    pub fn trajectory_starts_at_command(&self) -> bool {
        if self.traj.is_empty() {
            return false;
        }
        let (pose0, _) = self.traj.eval(0.0);
        let Ok(q_first) = self.ik.solve(&pose0, Some(&self.q), None) else {
            return false;
        };
        let sent = self.sent_cranks_now();
        let first_sent: [f64; AXES] = match self.trim.cur {
            Some(cur) => core::array::from_fn(|i| q_first[i] - cur[i]),
            None => q_first,
        };
        let tol = A_G.to_radians() / (self.rate_hz * self.rate_hz);
        (0..AXES).all(|i| wrap(first_sent[i] - sent[i]).abs() <= tol)
    }

    /// Whether the held cranks have no platform pose: in `CrankHold` the last tick's FK
    /// failed, so `setpoint` is the last solvable pose, not the pose of the held `q`.
    pub fn held_without_pose(&self) -> bool {
        matches!(self.mode, ControlMode::CrankHold { .. }) && self.unreachable
    }

    /// Whether the measured cranks currently place nowhere (`follow_truth`'s FK failed): pose commands
    /// are refused while this holds, and the daemon's refusal replies name it.
    pub fn lost_pose(&self) -> bool {
        self.lost_pose
    }

    /// The mode a Hold/Stop leaves the engine in: a moving stream brakes through its filter, a moving
    /// trajectory brakes in crank space (#1684: freezing its setpoint read v/dt on the accel guard), anything
    /// at rest holds where it stands. While it brakes, `apply_cmd` refuses a new motion: taking it would
    /// discard the brake's velocity in one tick, the same reading.
    pub(super) fn brake_or_hold(&mut self) {
        if matches!(
            self.mode,
            ControlMode::PoseStream { .. } | ControlMode::PoseBrake
        ) && self.pose_filter.is_moving()
        {
            self.mode = ControlMode::PoseBrake;
        } else if matches!(
            self.mode,
            ControlMode::Trajectory { .. } | ControlMode::CrankBrake { .. }
        ) && self.enter_crank_brake()
        {
            // `enter_crank_brake` set the mode.
        } else if matches!(self.mode, ControlMode::CrankHold { .. }) {
            // Already holding the brake's final cranks exactly; a Hold{setpoint} here
            // would re-solve IK and step by the round-trip residual.
        } else {
            self.mode = ControlMode::Hold {
                pose: self.setpoint,
            };
        }
        self.stream.expired = false;
    }

    /// Enters `CrankBrake` from the last tick's raw crank velocity, decelerating at the spacing-ratio cap so
    /// the board's reading of the brake stays under `A_G` at any spacing in the window (`tag_grid`). At rest
    /// (or with no tick to measure a velocity from) there is nothing to brake. Each leg's velocity is
    /// clamped to the crank ceiling `V_MAX_RAD_S` first: `raw_vel` averages over the last gap, so an
    /// encoder jump measured across a short gap reads far past any speed a trajectory can command, and
    /// unclamped it would stretch the brake far past the motion it stops.
    fn enter_crank_brake(&mut self) -> bool {
        let v0: [f64; AXES] =
            core::array::from_fn(|i| self.raw_vel[i].clamp(-v_max_rad_s(i), v_max_rad_s(i)));
        let vmax_deg = v0.iter().map(|v| v.abs().to_degrees()).fold(0.0, f64::max);
        if !vmax_deg.is_finite() || vmax_deg <= STILL_DEG_S || !self.last_raw_t.is_finite() {
            return false;
        }
        let cap = a_cap_at(self.pose_filter.rho_max()).min(A_G);
        self.mode = ControlMode::CrankBrake {
            q0: self.last_raw_q,
            v0,
            t0: self.last_raw_t,
            dur: vmax_deg / cap,
        };
        true
    }

    /// Re-seats the active mode after a trim drop (`trim.rs` `apply` froze it at none with the
    /// check `FK(sent + target)` failing): the dropped offset is folded into what the mode
    /// commands next, so the next tick sends what the drop tick sent instead of stepping by
    /// `|cur|`. A trajectory's samples are poses, so no crank offset can fold into them: there
    /// the trim is frozen at the dropped value instead. A stream whose sent cranks have no pose
    /// freezes the same way.
    ///
    /// An arm that folds moves every kept trimmed-frame angle by the dropped offset
    /// (`shift_frame`): they were stored this tick, before the drop, in the pre-drop frame, so
    /// a Hold re-entering the brake from the tracker in the next intake would brake from cranks
    /// `|cur|` away from what was sent, and the encoder's next rate would read a spike of
    /// `cur/dt`. The freeze arms keep the pre-drop frame (the trim stays subtracted), so they
    /// do not shift.
    pub(super) fn reseat_after_trim_drop(&mut self, t: f64, sent: [f64; AXES], cur: [f64; AXES]) {
        let step: [f64; AXES] = core::array::from_fn(|i| -cur[i]);
        match self.mode {
            ControlMode::CrankHold { .. } => {
                self.shift_frame(&step);
                // The held cranks changed; nothing has judged their pose yet, and
                // `setpoint` still describes the pre-drop cranks. Read as held without
                // a pose until the next tick's FK judges honestly, or a pose target
                // drained in this window is seeded from the stale setpoint.
                self.unreachable = true;
            }
            ControlMode::CrankBrake { .. } => {
                self.shift_frame(&step);
            }
            ControlMode::Trajectory { .. } => self.freeze_trim_at(cur, sent),
            ControlMode::PoseStream { .. } | ControlMode::PoseBrake => {
                match self.solve_fk(t, &sent) {
                    Some(p) => {
                        self.shift_frame(&step);
                        self.setpoint = p;
                        // Keep the filter's velocity: re-seating x alone keeps the sent
                        // command's velocity, and the verified plan was made for the old x.
                        self.pose_filter.x = self.tube.coords(&p);
                        self.pose_filter.plan_tgt = None;
                        self.tube.reset(&p);
                    }
                    None => self.freeze_trim_at(cur, sent),
                }
            }
            ControlMode::Hold { .. } => match self.solve_fk(t, &sent) {
                Some(p) => {
                    self.shift_frame(&step);
                    self.setpoint = p;
                    self.mode = ControlMode::Hold { pose: p };
                }
                None => {
                    self.shift_frame(&step);
                    self.mode = ControlMode::CrankHold { q: sent };
                    // FK of the sent cranks just failed above, and `setpoint` still
                    // describes the pre-drop cranks: held without a pose from here.
                    self.unreachable = true;
                }
            },
        }
    }

    /// Moves every kept angle that stands in the trimmed frame by `step`: the encoder's last
    /// read, the raw-velocity tracker's last cranks, the held cranks and a live brake's or
    /// crank hold's cranks. Called the moment the trim jumps — taken whole in `step`, dropped
    /// in `reseat_after_trim_drop` — so no kept angle is left standing in the old frame and no
    /// rate formed later reads the jump as motion (#2048). Rates and poses need no shift: a
    /// constant offset does not change them, and `setpoint` is a pose.
    pub(super) fn shift_frame(&mut self, step: &[f64; AXES]) {
        if self.enc.initialized {
            for i in 0..AXES {
                self.enc.q[i] += step[i];
            }
        }
        for i in 0..AXES {
            self.last_raw_q[i] += step[i];
            self.q[i] += step[i];
        }
        match &mut self.mode {
            ControlMode::CrankBrake { q0, .. } => {
                for i in 0..AXES {
                    q0[i] += step[i];
                }
            }
            ControlMode::CrankHold { q } => {
                for i in 0..AXES {
                    q[i] += step[i];
                }
            }
            _ => {}
        }
    }

    /// Freezes a dropped trim at the value it had instead of at none: the sent command keeps
    /// subtracting the same `cur`, so it does not step, and the ramp resumes smoothly when the
    /// next motion command clears `frozen`. `q` goes back to the raw cranks (`sent + cur`):
    /// the drop tick left it in sent space, and `sent_cranks_now` would subtract `cur` twice
    /// in the intake window before the next tick overwrites it.
    fn freeze_trim_at(&mut self, cur: [f64; AXES], sent: [f64; AXES]) {
        self.q = core::array::from_fn(|i| sent[i] + cur[i]);
        self.trim.cur = Some(cur);
    }

    /// One tick of `CrankBrake`: the quadratic from `q0` at `t0` along `v0` decelerating to rest over `dur`
    /// (each leg's deceleration is its share of the cap, `enter_crank_brake`), then `CrankHold` at the
    /// final cranks. The brake is defined in crank space: `q_brake` is commanded every tick whether or
    /// not FK can place it — FK only maintains the pose bookkeeping (`setpoint`, `unreachable`) when it
    /// succeeds, so an unsolvable tail cannot freeze the command mid-brake.
    pub(super) fn brake_crank(
        &mut self,
        t: f64,
        q0: [f64; AXES],
        v0: [f64; AXES],
        t0: f64,
        dur: f64,
    ) -> [f64; AXES] {
        self.pose_filter.note_spacing(self.filter_dt());
        let s = (t - t0).clamp(0.0, dur);
        let q_brake: [f64; AXES] =
            core::array::from_fn(|i| q0[i] + v0[i] * (s - s * s / (2.0 * dur)));
        self.q = q_brake;
        match self.solve_fk(t, &q_brake) {
            Some(p) => {
                self.setpoint = p;
                self.unreachable = false;
            }
            None => {
                self.unreachable = true;
            }
        }
        if t - t0 >= dur {
            self.mode = ControlMode::CrankHold { q: q_brake };
        }
        q_brake
    }

    pub(super) fn brake_pose_stream(&mut self) -> [f64; AXES] {
        let dt = self.filter_dt();
        let (x, stopped) = self
            .tube
            .with_map(&self.ik, |map| self.pose_filter.brake_with(dt, map));
        let q = self.command_filtered(&x);
        if self.unreachable || stopped {
            self.mode = ControlMode::Hold {
                pose: self.setpoint,
            };
        }
        q
    }

    /// Counts the commanded pose (the setpoint: on an unreachable pose, the one still held) against the tube of certified targets
    /// (`Tube::observe`), and keeps where an excursion began.
    pub(super) fn observe_tube(&mut self, pose: &[f64; AXES]) {
        if let Some(exit) = self.tube.observe(pose) {
            self.tube_exit = Some(exit);
        }
    }

    /// Forgets the raw-velocity tracker: the next finite tick re-seeds it instead of averaging a
    /// velocity across the gap or jump that interrupted the tick stream.
    pub(super) fn reset_raw_tracker(&mut self) {
        self.raw_vel = [0.0; AXES];
        self.last_raw_t = f64::NAN;
    }

    pub fn is_trim_frozen(&self) -> bool {
        self.trim.frozen
    }

    /// How many times the trim was dropped since the engine was made (`TrimState::apply`): nothing takes a drop back, not a
    /// freeze at the dropped value either (#1995).
    pub fn trim_drops(&self) -> u64 {
        self.trim.dropped
    }

    /// Commands `pose` in cranks (`step_mode`'s Hold and Trajectory arms, the brake's reseats):
    /// reachable, it becomes the raw `q` and the `setpoint`; unreachable, both still stand and
    /// the held `q` is commanded on, so nothing steps by the unreachable pose.
    pub(super) fn command_pose(&mut self, pose: [f64; AXES]) -> [f64; AXES] {
        let (q, ok) = self.ik.reach(&pose, Some(&self.q), None);
        self.unreachable = !ok.iter().all(|&b| b);
        if !self.unreachable {
            self.q = q;
            self.setpoint = pose;
        }
        self.q
    }

    /// FK of `q` seeded from the last solvable cranks (`fk_guess`), kept beside `command_pose`:
    /// the brake's ticks judge poses through it while `step` maintains the seed.
    pub(super) fn solve_fk(&mut self, t: f64, q: &[f64; AXES]) -> Option<[f64; AXES]> {
        solve_fk_seeded(&self.ik, t, q, &mut self.fk_guess, &mut self.far_t)
    }

    /// The span the pose filter steps this tick: the spacing of the tick's tag from the one before (what the board reads the filter's
    /// velocity over), or one period before there is a tick to measure it from.
    pub(super) fn filter_dt(&self) -> f64 {
        if self.tag_dt.is_finite() && self.tag_dt > 0.0 {
            self.tag_dt
        } else {
            1.0 / self.rate_hz
        }
    }
}
