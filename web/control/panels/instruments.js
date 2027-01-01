// The instruments (dark panels: Pose · Cranks, Tracking, Drives, Camera) and their one sampling per
// frame: the feed every time chart reads (web/control/chart/timechart.js), then each panel's numbers. Built in
// the desk's order (a phone stacks them so); web/control/page.js gives the frame, the host's block, the goal (sync.js goalOf),
// the page's mode, the host's words (hello: h) and the sliders' pose.
import { cameraPanel } from 'hwc/control/panels/camera.js';
import { drivesPanel, trackingPanel } from './drives.js';
import { legLag } from '../chart/legbars.js';
import { timelinePanel } from './timeline.js';
import { balanceInputs, progress, status } from '../status.js';
import { machineOn } from 'hwc/control/gate/powerstate.js';
import { ang, dist } from 'hwc/control/units.js';
import { RPM } from 'hwc/shared/units.js';

const PLAYING = Object.freeze({ text: 'recording', tone: 'cool' }); // a run played in place: its frames are not the machine's now

export function instrumentsPanel(desk, app, feed, first, { machine, disturbs, catcher }) {
  const timeline = timelinePanel(desk, feed);
  const tracking = trackingPanel(desk, feed);
  const drives = drivesPanel(desk, feed, { rpmMax: first.rpmMax, torqueShare: first.torqueShare });
  const camera = cameraPanel(desk, app, first.kind, { model: app.rig.camera.model, size: [640, 480] }); // size: camd's grey frame
  const sample = (f, host, goal, mode, h, sliders) => {
    const load = f.sim?.load ?? null, rpm = host.qd ? Math.max(...host.qd.map((w) => Math.abs(w) * h.ratio * RPM)) : null;
    const toGoal = dist(host.pose, goal), lag = dist(host.pose, host.setpoint), b = catcher.ball();
    feed.push({ ...disturbs.sample(f), t: host.t, goal, pose: host.pose, q: host.q, qTarget: host.qTarget,
      loadMax: load ? 100 * Math.max(...load) : null, wMax: rpm == null ? null : (100 * rpm) / h.rpmMax,
      dist: toGoal, lag, ballR: b ? Math.hypot(...b.pos) : null, estR: host.est?.ok && host.est.pos ? Math.hypot(...host.est.pos) : null });
    const toDeg = ang(host.pose, goal), lagDeg = ang(host.pose, host.setpoint);
    machine.update({ status: host.playback ? PLAYING : catcher.status(status(f, { mode, goal: mode === 'move' ? sliders : goal, ...balanceInputs(h) })), progress: progress(f),
      ...(host.power && !machineOn(f) ? { dist: null, deg: null } : { dist: toGoal, deg: toDeg }) });
    timeline.update(feed.hist.last(), lag);
    drives.update(load);
    tracking.update(toGoal, lag, toDeg, lagDeg, legLag(host));
  };
  return { timeline, drives, camera, sample };
}
