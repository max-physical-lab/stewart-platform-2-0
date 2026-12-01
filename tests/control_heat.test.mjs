// The heat legend's colour stops (web/control/heat.js): the clearance stop is the host's (the heat reply's clear,
// space/terms.py CLEAR), so the page takes it from the answer instead of a number of its own.
import assert from 'node:assert/strict';
import test from 'node:test';
import { heatStops } from '../web/control/heat.js';

test('the legend stops follow the clearance the host sends', () => {
  assert.deepEqual(heatStops(1.5), [[-1, '--heat-in'], [0, '--heat-hot'], [1.5, '--heat-warm'], [4, '--heat-cool']]);
  assert.deepEqual(heatStops(2.25).map(([d]) => d), [-1, 0, 2.25, 4]);
});
