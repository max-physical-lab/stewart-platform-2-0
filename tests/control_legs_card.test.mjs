// The calibration panel’s current input uses the host bounds.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { readFileSync } from 'node:fs';
import { install } from './dom.mjs';

install();
const { setVerbs } = await import('../web/control/verbmsg.js');
setVerbs(JSON.parse(readFileSync(new URL('./verb_rows.json', import.meta.url), 'utf8'))); // the move row (hello.verbs)

test('happy-dom: textContent is one text child node; \'\' leaves none', () => {
  const td = document.createElement('td');
  td.textContent = '1.0';
  assert.equal(td.childNodes.length, 1);
  assert.equal(td.firstChild.nodeType, 3);
  assert.equal(td.textContent, '1.0');
  td.textContent = '';
  assert.equal(td.childNodes.length, 0);
});

test('the run-current box before the hello: min, max and start are the host\'s (host/base/currents.py)', async () => {
  const { CURRENT_BOX } = await import('../web/control/calibrate/legs.js');
  const py = readFileSync(new URL('../host/base/currents.py', import.meta.url), 'utf8');
  const range = /^CURRENT_MIN, CURRENT_MAX, CURRENT_DEFAULT = (\d+), (\d+), \d+/m.exec(py);
  const start = /^CURRENT_PAGE_DEFAULT = (\d+)/m.exec(py);
  assert.ok(range && start, 'host/base/currents.py has the three current constants');
  assert.deepEqual(CURRENT_BOX, { min: Number(range[1]), max: Number(range[2]), value: Number(start[1]) });
});
