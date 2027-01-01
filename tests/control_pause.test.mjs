// The Pause button's state (web/control/pause.js): what the host says, and what this page asked
// that the host has not shown yet.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { VIEW, state } from '../web/control/pause.js';
import { install } from 'hwc/test-dom.mjs';
import { useVerbRows, confirmed } from './control_rows.mjs';
import { cmd } from '../web/control/proto/cmd.js';

install();
useVerbRows(); // the page's rows: the press is built and sent by cmd.run, as the page sends it

test('pause state: the host\'s, until a request of this page shows', () => {
  assert.equal(state(false, null), 'running');
  assert.equal(state(true, null), 'paused');
  assert.equal(state(false, true), 'pausing'); // frames sent before the host took it
  assert.equal(state(true, true), 'paused');
  assert.equal(state(true, false), 'resuming');
  assert.equal(state(false, false), 'running');
});

test('pause view: the badge (with Resume) exactly while paused or resuming', () => {
  for (const [s, v] of Object.entries(VIEW)) assert.equal(v.badge, s === 'paused' || s === 'resuming', s);
  assert.equal(VIEW.paused.label, 'Resume');
  assert.equal(VIEW.running.label, 'Pause');
});

// the toggle's pressed look is aria-pressed (no .on class); a press before the first paint does not throw; a failed send
// leaves the pressed state at the host's (the send throws: nothing was asked)
test('the Pause toggle: pressed is aria-pressed; a failed ask returns it to the host\'s state', async () => {
  const { pauseControl } = await import('../web/control/pause.js');
  document.addEventListener ??= () => {};
  let fail = false;
  const sent = [];
  const p = pauseControl((on) => cmd.run((m) => { if (fail) throw new Error('link down'); sent.push(m.on); }, 'sim', 'pause', { on }));
  p.hello({ paused: false });
  p.frame(confirmed({ paused: false, t: 0 }));
  assert.equal(p.button.getAttribute('aria-pressed'), 'false');
  assert.equal(p.button.classList.contains('on'), false, 'no manual .on class');
  fail = true;
  assert.throws(() => p.button.dispatchEvent(new Event('click')), /link down/);
  assert.equal(p.button.getAttribute('aria-pressed'), 'false', 'back to the host\'s running state');
  fail = false;
  p.button.dispatchEvent(new Event('click'));
  assert.deepEqual(sent, [true]);
  assert.equal(p.button.getAttribute('aria-pressed'), 'true', 'pausing: pressed');
  p.frame(confirmed({ paused: true, t: 1 }));
  assert.equal(p.button.getAttribute('aria-pressed'), 'true');
  assert.equal(p.button.classList.contains('on'), false);
});

// the host drives the pressed look too: a frame that says paused (or running) moves aria-pressed with no click of this page
test('the Pause toggle follows the host\'s frames: aria-pressed with no click', async () => {
  const { pauseControl } = await import('../web/control/pause.js');
  document.addEventListener ??= () => {};
  const p = pauseControl(() => {});
  p.hello({ paused: false });
  p.frame(confirmed({ paused: true, t: 2 }));
  assert.equal(p.button.getAttribute('aria-pressed'), 'true', 'host paused: pressed');
  p.frame(confirmed({ paused: false, t: 2.5 }));
  assert.equal(p.button.getAttribute('aria-pressed'), 'false', 'host running again: not pressed');
});

test('pause: its changed() is called on each repaint (the gate reads paused from it)', async () => {
  const { pauseControl } = await import('../web/control/pause.js');
  let n = 0;
  const pc = pauseControl(() => {}, { changed: () => { n += 1; } });
  pc.hello({ paused: false, t: 0 });
  const after = n;
  pc.frame({ paused: true, t: 1 });
  assert.ok(n > after, 'a frame that changes the pause repaints and tells the gate');
});
