// The smoke's power step on fixtures (powerstep.mjs, run in the page by smoke.mjs on felix): Enable is taken from a cold machine, a machine
// already on needs no click, and nothing is decided before the page's controls say so.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { install } from 'hwc/test-dom.mjs';
import { powerStepInPage } from './powerstep.mjs';

install();

const page = (enable, script) => {
  document.body.innerHTML = `<button data-verb="power.enable" aria-disabled="${enable}"></button><button data-mode="script" aria-disabled="${script}"></button>`;
  return powerStepInPage();
};

test('a cold machine: Enable is enabled and Script is not, so the step is to enable', () => {
  assert.equal(page('false', 'true'), 'enable');
});

test('a machine already on: Script is enabled, Enable is not, so no click is needed', () => {
  assert.equal(page('true', 'false'), 'on');
});

test('before the host reaches the page neither is enabled: the step waits (null), it does not click', () => {
  assert.equal(page('true', 'true'), null);
});

test('when both read as enabled, the machine is on (no click on a live machine)', () => {
  assert.equal(page('false', 'false'), 'on');
});
