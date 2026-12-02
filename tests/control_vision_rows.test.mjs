// The vision rows store (web/control/calibrate/vision-rows.js): a row is kept once (a repeat at or before the last time is dropped), the
// poll's since is the last row's time, and the two downloads hold every row kept: the JSON as the rows, the CSV with its header and one
// line per row (a leg not measured is an empty cell).
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { visionRows } from '../web/control/calibrate/vision-rows.js';

const row = (at, e = [0.1, -0.7, 0.2, 0, 0.05, -0.01]) => ({ at, ok: true, e_deg: e, rms_deg: 0.02, rms_px: 1.1, corners: 24, trusted: true });

test('a row is kept once: a reply repeating a time does not add it; the since is the last kept time', () => {
  const v = visionRows();
  assert.equal(v.since(), null, 'none seen: the poll asks for all');
  assert.deepEqual(v.take([row(100), row(101)]).map((r) => r.at), [100, 101]);
  assert.deepEqual(v.take([row(101), row(102)]).map((r) => r.at), [102], 'the repeat of 101 is not taken');
  assert.equal(v.since(), 102);
  assert.equal(v.count(), 3);
  assert.equal(v.span(), 2);
});

test('the downloads hold every row kept: JSON as the rows, CSV as a header and one line a row (an unmeasured leg is an empty cell)', () => {
  const v = visionRows();
  v.take([row(0, [1, 2, 3, 4, 5, 6]), { at: 1, ok: false, why: 'board not detected', corners: 0, trusted: false }]);
  assert.equal(JSON.parse(v.json()).length, 2);
  const [head, a, b] = v.csv().split('\n');
  assert.equal(head, 'at,ok,why,leg0_deg,leg1_deg,leg2_deg,leg3_deg,leg4_deg,leg5_deg,rms_deg,rms_px,corners,trusted');
  assert.equal(a, `${new Date(0).toISOString()},true,"",1,2,3,4,5,6,0.02,1.1,24,true`);
  assert.equal(b, `${new Date(1000).toISOString()},false,"board not detected",,,,,,,,,0,false`, 'no e_deg: empty leg cells; the reason is JSON-quoted');
});
