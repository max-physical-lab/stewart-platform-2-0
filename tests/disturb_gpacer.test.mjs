// gpacer.js (the stream's pacing, one press's own state): a send at once when the last is old enough, else the newest vector at its
// time; stop() ends the timer, the beat and the queued vector, so nothing follows a stop.
import assert from 'node:assert/strict';
import test from 'node:test';
import { timing } from '../web/control/timing.js';
import { makePacer } from '../web/control/disturb/gpacer.js';
import { install } from 'hwc/test-dom.mjs';
import { useVerbRows } from './control_rows.mjs';

install();
useVerbRows(); // the stream message is a verb row: the rows the page ships

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const gap = timing.gesture.send + 40;

test('the first vector goes at once; a vector pushed inside the send gap waits for its time, and the newest one is the one sent', async () => {
  const sent = [];
  const p = makePacer((make) => sent.push(make()));
  p.push([1, 0, 0]);
  assert.equal(sent.length, 1, 'at once');
  p.push([2, 0, 0]);
  p.push([3, 0, 0]);
  assert.equal(sent.length, 1, 'held inside the gap');
  assert.deepEqual(p.pending(), [3, 0, 0]);
  await sleep(gap);
  assert.equal(sent.length, 2, 'the newest goes at its time');
  assert.deepEqual(p.pending(), null);
  p.stop();
});

test('stop() ends the queued vector: nothing waiting is sent after it', async () => {
  const sent = [];
  const p = makePacer((make) => sent.push(make()));
  p.push([1, 0, 0]);
  p.push([2, 0, 0]);
  p.stop();
  await sleep(gap);
  assert.equal(sent.length, 1, 'only the vector already sent');
  assert.equal(p.pending(), null, 'the queue is empty after stop');
});

test('stop() ends the beat: a beat set before stop never fires after it', async () => {
  let beats = 0;
  const p = makePacer(() => {});
  p.beat(() => { beats++; });
  p.stop();
  await sleep(timing.gesture.beat + 60);
  assert.equal(beats, 0, 'no beat after stop');
});
