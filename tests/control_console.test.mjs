// This machine's TOOL row on the console: its tool list (web/control/tools.js) with its pictograms (web/control/disturb/gicons.js).
import assert from 'node:assert/strict';
import test from 'node:test';
import { install } from 'hwc/test-dom.mjs';

install();
// happy-dom nodes lack the few DOM calls the console makes on placement and hit tests
const proto = document.createElement('div').constructor.prototype;
proto.contains = function contains(n) { return n === this || [...this.querySelectorAll("*")].includes(n); };
proto.getBoundingClientRect = () => ({ left: 0, right: 0, top: 0, bottom: 0 });
const appended = [];
const noop = () => {};
const mq = () => ({ matches: false, addEventListener: noop });
Object.assign(globalThis, { window: { matchMedia: mq, addEventListener: noop, innerWidth: 1280 },
  localStorage: { getItem: () => null, setItem: noop, removeItem: noop } });
document.body.append = (...n) => appended.push(...n.filter((x) => x.getAttribute?.('data-kit') !== 'reasons')); // the kit's reason box is not the console's
document.addEventListener = noop;
const { makeConsole: makeBar } = await import('hwc/control/console.js');
const { icon } = await import('../web/control/disturb/gicons.js');
const { TOOLS } = await import('../web/control/tools.js');
const SVG_NS = 'http://www.w3.org/2000/svg';

const feed = { span: () => 1, setSpan: noop, onSpan: noop };
const bar = () => makeBar({ onGhost: noop, onRate: noop, feed, onReset: noop, show: [], pause: document.createElement('button'), icons: icon, tools: TOOLS });
const every = (root) => [root, ...root.querySelectorAll("*")];

test('the tool icons are SVG in the SVG namespace: icon() declares it, so the parsed pictogram draws (a null namespace draws nothing)', () => {
  assert.match(icon('move', 15), /^<svg xmlns="http:\/\/www\.w3\.org\/2000\/svg" /);
  const b = bar();
  b.tools({ use: () => ({ ok: true }), tool: () => 'move', onTool: (fn) => fn('move', true), reason: () => null });
  const svgs = every(b.root).filter((n) => n.localName === 'svg'); // an SVG element's tagName keeps its case (svg)
  assert.equal(svgs.length, 2, 'Move and Hand each carry one pictogram');
  assert.deepEqual(every(b.root).filter((n) => n.className?.split?.(' ').includes('lbl')).map((n) => n.textContent), ['Drag', 'Disturb']);
  for (const s of svgs) assert.equal(s.namespaceURI, SVG_NS);
});
