// The machine switcher (web/control/hubswitch.js): each hub's words, and only a running hub that is not this tab's is a link.
import assert from 'node:assert/strict';
import test from 'node:test';
import { install } from './dom.mjs';

install();
document.body.replaceChildren();
const { hubSwitch, hubView, inPage } = await import('../web/control/hubswitch.js');

const DOC = { hubs: [
  { name: 'sim', url: 'http://h:8730/control.html', self: true, up: true, kind: 'sim' },
  { name: 'real', url: 'http://h:8731/control.html', self: false, up: true, kind: 'real', power: 'off' }] };

test('a hub says whether it runs, whose tab it is, and an emulator behind the real hub', () => {
  assert.deepEqual(hubView(DOC.hubs[0]), { label: 'SIM', state: 'this tab', tone: 'self' });
  assert.deepEqual(hubView(DOC.hubs[1]), { label: 'REAL', state: 'drives off', tone: 'up' });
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
  assert.deepEqual(hubView({ ...both, self: false }), { label: 'BOTH · real', state: 'real + sim', tone: 'up' });
  const plain = hubSwitch({ get: () => new Promise(() => {}), every: () => 0, view: null });
  plain.paint(doc);
  assert.equal(plain.root.children[1].getAttribute('aria-current'), 'page');
  assert.equal(plain.root.children[2].getAttribute('href'), 'http://h:8731/control.html?view=both');
  const inBoth = hubSwitch({ get: () => new Promise(() => {}), every: () => 0, view: 'both' });
  inBoth.paint(doc);
  assert.equal(inBoth.root.children[2].getAttribute('aria-current'), 'page');
  assert.equal(inBoth.root.children[1].getAttribute('href'), 'http://h:8731/control.html', 'the real hub alone is a link from Both');
});

test('a press on a machine of the page\'s build moves the line, not the page; another build, a view or a modifier loads its page', () => {
  const sim = { ...DOC.hubs[0], port: 8730, sha: 'a' }, real = { ...DOC.hubs[1], port: 8731, sha: 'a' };
  assert.equal(inPage(real, sim, null), true);
  assert.equal(inPage({ ...real, sha: 'b' }, sim, null), false, 'another build may not speak this page\'s protocol');
  assert.equal(inPage({ ...real, sha: null }, sim, null), false);
  assert.equal(inPage(real, sim, 'both'), false, 'the Both view is its own page');
  assert.equal(inPage({ ...real, view: 'both' }, sim, null), false);
  assert.equal(inPage({ ...real, up: false }, sim, null), false);
  assert.equal(inPage(real, null, null), false, 'a page no hub served (the dev server) loads the hub\'s page');
  let port = 8730;
  const moved = [];
  const s = hubSwitch({ get: () => new Promise(() => {}), every: () => 0, view: null, here: { port: () => port },
    onSwitch: (h) => { moved.push(h.name); port = h.port; } });
  s.paint({ hubs: [sim, real] });
  const [a, b] = s.root.children;
  assert.equal(a.getAttribute('aria-current'), 'page');
  assert.match(b.title, /^switch this tab to REAL/, 'a hub the press switches to in place says so');
  const press = (node, init = {}) => { const e = new MouseEvent('click', { bubbles: true, cancelable: true, button: 0, ...init }); node.dispatchEvent(e); return e.defaultPrevented; };
  assert.equal(press(b, { metaKey: true }), false, '⌘-click: a new tab, the browser\'s');
  assert.deepEqual(moved, []);
  assert.equal(press(b), true);
  assert.deepEqual(moved, ['real']);
  assert.equal(b.getAttribute('aria-current'), 'page');
  assert.equal(b.getAttribute('href'), null, 'this tab\'s machine is no link');
  assert.equal(a.getAttribute('href'), 'http://h:8730/control.html', 'and the page\'s own hub is one again');
  s.paint({ hubs: [sim, { ...real, sha: 'b' }] });
  assert.equal(press(a), true, 'back to the page\'s own hub: its build');
  assert.deepEqual(moved, ['real', 'sim']);
  assert.match(b.title, /^open REAL/, 'a hub of another build loads its page, and says so');
});
