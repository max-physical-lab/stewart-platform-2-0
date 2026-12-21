// The host's collision report as web/shared/inspect.js hands it on (attachInspect.report): the host sends minClearance null
// when nothing is within the margin (space/report.py: JSON has no infinity) and a number otherwise. A report with no
// minClearance at all (an older host, a malformed answer) is unknown, not a measured "> margin": it is an error, never Infinity.
import assert from 'node:assert/strict';
import test from 'node:test';
import { attachInspect } from '../web/shared/inspect.js';

const viewer = {
  THREE: {
    Group: class { constructor() { this.children = []; } add(o) { this.children.push(o); } },
    BufferGeometry: class { setAttribute() {} },
    Float32BufferAttribute: class {},
    Points: class {},
    LineBasicMaterial: class {},
    PointsMaterial: class {},
    LineSegments: class {},
  },
  scene: { add() {} },
  render() {},
};
const org = { parts: new Map(), reset() {}, style() {} };
const kin = { applyState() {} };
const { report } = attachInspect(viewer, org, kin);
const answer = (payload) => {
  globalThis.fetch = async () => ({ ok: true, status: 200, json: async () => payload });
};
const POSE = [0, 0, 0, 0, 0, 0];

test('a measured clearance is handed on, and null (nothing within the margin) stays the >margin sentinel', async () => {
  answer({ ok: true, minClearance: 1.26, collisions: [], near: [], contacts: [] });
  assert.equal((await report(POSE)).minClearance, 1.26);
  answer({ ok: true, minClearance: null, collisions: [], near: [], contacts: [] });
  assert.equal((await report(POSE)).minClearance, Infinity);
});

test('a report with no minClearance is an error, not Infinity', async () => {
  answer({ ok: true, collisions: [], near: [], contacts: [] });
  await assert.rejects(report(POSE), /minClearance/);
});
