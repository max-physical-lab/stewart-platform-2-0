// The heat legend's colour stops (web/control/heat.js): the clearance and the fade are the host's (the heat reply's clear and fade,
// space/heat.py FADE, space/terms.py CLEAR), so the page takes both from the answer instead of numbers of its own.
import assert from 'node:assert/strict';
import test from 'node:test';
import { heatStops } from '../web/control/heat.js';

test('the legend stops follow the clearance the host sends', () => {
  assert.deepEqual(heatStops(1.5, 4), [[-1, '--heat-in'], [0, '--heat-hot'], [1.5, '--heat-warm'], [4, '--heat-cool']]);
  assert.deepEqual(heatStops(2.25, 4).map(([d]) => d), [-1, 0, 2.25, 4]);
});

test('the fade stop is the host\'s fade the answer sends, not a page number', () => {
  assert.deepEqual(heatStops(1.5, 6)[3], [6, '--heat-cool']);
});
