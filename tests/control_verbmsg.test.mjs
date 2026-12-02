// The builder's own checks (web/control/verbmsg.js verbMsg), on synthetic verb rows: what a null means (an optional declared arg is left
// out, a required one is refused), and what a non-finite number does (JSON.stringify writes NaN and ±Infinity as null on the wire, so
// it is refused, in a declared arg or anywhere inside an open row's field, nested or not).
import assert from 'node:assert/strict';
import test from 'node:test';
import { verbMsg } from '../web/control/verbmsg.js';

const row = (extra = {}) => ({ type: 't', lease: 'lease', args: {}, ...extra });

test('an optional declared arg given null is left out of the message (null means not given), a required one is refused', () => {
  const opt = row({ args: { 'k?': 'int' } });
  assert.deepEqual(verbMsg(opt, { k: null }), { type: 't' });
  assert.deepEqual(verbMsg(opt, {}), { type: 't' });
  const bounded = row({ args: { 'k?': 'int' }, bounds: { k: [0, 5] } });
  assert.deepEqual(verbMsg(bounded, { k: null }), { type: 't' }, 'a bounded optional null is not checked against the bounds');
  const req = row({ args: { k: 'int' } });
  assert.throws(() => verbMsg(req, { k: null }), (e) => e instanceof RangeError && /t: k is needed/.test(e.message));
  assert.throws(() => verbMsg(req, {}), /k is needed/);
});

test('a null value default (the enum row\'s valueDefaults) is not a value either: an optional arg is left out, a required one is refused', () => {
  const vd = { mode: { balance: { k: null } } };
  assert.deepEqual(verbMsg(row({ args: { mode: 'enum', 'k?': 'int' }, valueDefaults: vd }), { mode: 'balance' }), { type: 't', mode: 'balance' });
  assert.throws(() => verbMsg(row({ args: { mode: 'enum', k: 'int' }, valueDefaults: vd }), { mode: 'balance' }), /k is needed/);
});

test('a declared arg given NaN or ±Infinity is refused, bounded or not (the wire would carry null)', () => {
  const unbounded = row({ args: { x: 'float' } });
  for (const x of [NaN, Infinity, -Infinity]) {
    assert.throws(() => verbMsg(unbounded, { x }), RangeError, `unbounded ${x}`);
    assert.throws(() => verbMsg(row({ args: { x: 'float' }, bounds: { x: [0, 1] } }), { x }), RangeError, `bounded ${x}`);
  }
  assert.deepEqual(verbMsg(unbounded, { x: -2.5 }), { type: 't', x: -2.5 });
  assert.deepEqual(verbMsg(unbounded, { x: [1, 2] }), { type: 't', x: [1, 2] });
  assert.throws(() => verbMsg(row({ args: { xs: 'floats' } }), { xs: [1, NaN] }), RangeError, 'an element of a list');
});

test('an open row refuses NaN, Infinity and -Infinity as its field, and inside a nested object or array (JSON turns all three into null)', () => {
  const open = row({ open: true });
  for (const x of [NaN, Infinity, -Infinity]) {
    assert.throws(() => verbMsg(open, { height: x }), RangeError, `field ${x}`);
    assert.throws(() => verbMsg(open, { cfg: { deep: { v: x } } }), RangeError, `nested object ${x}`);
    assert.throws(() => verbMsg(open, { pts: [0, [1, x]] }), RangeError, `nested array ${x}`);
  }
  assert.throws(() => verbMsg(open, { height: null }), /height is null/, 'a null field still says so');
});

test('an open row sends finite numbers, nested or not, unchanged', () => {
  const msg = verbMsg(row({ open: true }), { height: 1.5, cfg: { deep: { v: -0 }, list: [0, -2, 3e8] } });
  assert.deepEqual(msg, { type: 't', height: 1.5, cfg: { deep: { v: -0 }, list: [0, -2, 3e8] } });
  assert.equal(JSON.stringify(msg), '{"type":"t","height":1.5,"cfg":{"deep":{"v":0},"list":[0,-2,300000000]}}');
});
