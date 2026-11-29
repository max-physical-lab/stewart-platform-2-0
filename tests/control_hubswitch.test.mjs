// The machine switcher (web/control/hubswitch.js): each hub's words, and only a running hub that is not this tab's is a link.
import assert from 'node:assert/strict';
import test from 'node:test';
import { install } from './fake_dom.mjs';

install();
document.body = document.createElement('body');
const { hubSwitch, hubView } = await import('../web/control/hubswitch.js');

const DOC = { hubs: [
  { name: 'sim', url: 'http://h:8730/control.html', self: true, up: true, kind: 'sim' },
  { name: 'real', url: 'http://h:8731/control.html', self: false, up: true, kind: 'real', power: 'off' }] };

test('a hub says whether it runs, whose tab it is, and an emulator behind the real hub', () => {
  assert.deepEqual(hubView(DOC.hubs[0]), { label: 'SIM', state: 'this tab', tone: 'self' });
  assert.deepEqual(hubView(DOC.hubs[1]), { label: 'REAL', state: 'drives off · switch', tone: 'up' });
  assert.equal(hubView({ name: 'real', up: false }).state, 'not running');
  assert.equal(hubView({ name: 'real', up: true, kind: 'emu' }).label, 'REAL · emu');
});

test('only a running hub other than this tab is a link', () => {
  const s = hubSwitch({ get: () => new Promise(() => {}), every: () => 0 });
  s.paint(DOC);
  const [sim, real] = s.root.children;
  assert.equal(sim.getAttribute('href'), null);
  assert.equal(real.getAttribute('href'), 'http://h:8731/control.html');
  s.paint({ hubs: [DOC.hubs[0], { ...DOC.hubs[1], up: false }] });
  assert.equal(real.getAttribute('href'), null, 'a hub that stopped answering is no link');
});

test('a hub\'s view is a segment of its own: BOTH on the real hub, this tab only where its view is shown', () => {
  const both = { name: 'both', url: 'http://h:8731/control.html?view=both', view: 'both', self: true, up: true, kind: 'real', power: 'on' };
  const doc = { hubs: [DOC.hubs[0], { ...DOC.hubs[1], self: true, view: null }, both] };
  assert.deepEqual(hubView({ ...both, self: false }), { label: 'BOTH · real', state: 'real + sim · switch', tone: 'up' });
  const plain = hubSwitch({ get: () => new Promise(() => {}), every: () => 0, view: null });
  plain.paint(doc);
  assert.equal(plain.root.children[1].getAttribute('aria-current'), 'page');
  assert.equal(plain.root.children[2].getAttribute('href'), 'http://h:8731/control.html?view=both');
  const inBoth = hubSwitch({ get: () => new Promise(() => {}), every: () => 0, view: 'both' });
  inBoth.paint(doc);
  assert.equal(inBoth.root.children[2].getAttribute('aria-current'), 'page');
  assert.equal(inBoth.root.children[1].getAttribute('href'), 'http://h:8731/control.html', 'the real hub alone is a link from Both');
});
