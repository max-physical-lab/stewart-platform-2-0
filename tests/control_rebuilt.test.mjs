// The reload prompt (web/control/rebuilt.js): shown only when a later hello names another build.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { install } from './dom.mjs';
import { reloadPrompt, stale } from '../web/control/rebuilt.js';

test('stale: needs a baseline and a build, and they differ', () => {
  assert.equal(stale(null, 'a'), false);
  assert.equal(stale('a', null), false);
  assert.equal(stale('a', 'a'), false);
  assert.equal(stale('a', 'b'), true);
});

test('prompt: hidden on the first hello and on a reconnect to the same build; shown after a rebuild; Reload reloads', () => {
  install();
  let reloads = 0;
  const p = reloadPrompt(() => reloads++);
  assert.equal(p.root.hidden, true);
  p.hello('aaa'); assert.equal(p.root.hidden, true);
  p.hello('aaa'); assert.equal(p.root.hidden, true);
  p.hello('bbb'); assert.equal(p.root.hidden, false);
  p.root.querySelector('button').dispatchEvent(new Event('click'));
  assert.equal(reloads, 1);
});

test('prompt: a host without a build never prompts', () => {
  install();
  const p = reloadPrompt(() => {});
  p.hello(null); p.hello(undefined);
  assert.equal(p.root.hidden, true);
});
