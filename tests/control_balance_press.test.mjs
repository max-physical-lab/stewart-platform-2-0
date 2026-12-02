// The Balance press's wire message is the one fixture tests/fixtures/balance_press.json pins: the page builds it from the verb row
// (web/control/proto/cmd.js build), and tests/test_verbs.py feeds the same file to realmodes.plan (review NIT d: one chain, page to host).
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import { cmd } from '../web/control/proto/cmd.js';
import { useVerbRows } from './control_rows.mjs';
useVerbRows();

test('the Balance press builds the fixture message from its verb row', () => {
  const want = JSON.parse(readFileSync(new URL('./fixtures/balance_press.json', import.meta.url), 'utf8'));
  assert.deepEqual(cmd.build('mode', null, { mode: 'balance' }), want);
});
