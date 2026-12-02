// The instruments (dark panels: Pose · Cranks, Tracking, Drives, Camera) and their one sampling per
// frame: the feed every time chart reads (web/control/chart/timechart.js), then each panel's numbers. Built in
// the desk's order (a phone stacks them so); web/control/main.js gives the frame, the host's block, the goal (the
// sliders' or the host's target), the page's mode and the host's words (hello: h).
import { cameraPanel } from './camera.js';
import { drivesPanel, trackingPanel } from './drives.js';
import { legLag } from '../chart/legbars.js';
import { timelinePanel } from './timeline.js';
import { balanceInputs, progress, status } from '../status.js';
import { ang, dist } from '../units.js';
import { RPM } from '../../shared/units.js';

export function instrumentsPanel(desk, app, feed, first, { now, disturbs, catcher, shadow }) {
  const timeline = timelinePanel(desk, feed);
  const tracking = trackingPanel(desk, feed);
  const drives = drivesPanel(desk, feed, { rpmMax: first.rpmMax, torqueShare: first.torqueShare });
  const eye = cameraPanel(desk, app);
  const sample = (f, host, goal, mode, h) => {
    const load = f.sim?.load ?? null, rpm = host.qd ? Math.max(...host.qd.map((w) => Math.abs(w) * h.ratio * RPM)) : null;
    const toGoal = dist(host.pose, goal), lag = dist(host.pose, host.rules.setpoint), b = catcher.ball();
    feed.push({ ...disturbs.sample(f), ...shadow.sample(f), t: host.t, goal, pose: host.pose, q: host.q, qTarget: host.qTarget,
      loadMax: load ? 100 * Math.max(...load) : null, wMax: rpm == null ? null : (100 * rpm) / h.rpmMax,
      dist: toGoal, lag, ballR: b ? Math.hypot(...b.pos) : null, estR: host.est ? Math.hypot(...host.est.pos) : null });
    const toDeg = ang(host.pose, goal), lagDeg = ang(host.pose, host.rules.setpoint);
    now.update({ status: catcher.status(status(f, { mode, goal, ...balanceInputs(h) })), progress: progress(f), dist: toGoal,
      deg: toDeg, t: host.t });
    timeline.update(feed.hist.last(), lag);
    drives.update(load);
    tracking.update(toGoal, lag, toDeg, lagDeg, legLag(host));
    eye.update(host);
  };
  return { timeline, drives, sample };
}
