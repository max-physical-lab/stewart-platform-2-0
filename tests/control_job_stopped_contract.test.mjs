// The job_stopped message agrees across the three places that name it: the host's schema definition (host/schema/page.schema.json
// $defs.job_stopped), the link's dispatch (web/control/link.js, onJobStopped), and the page's reads (the card's line, job.js; the
// registry's owner, web/control/window/registry.js; the calibrate window's event, web/control/page.js). A field the card reads that the schema lacks, or a
// dispatch the link does not make, fails here.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import { fileURLToPath } from 'node:url';

const ROOT = fileURLToPath(new URL('../', import.meta.url));
const read = (rel) => readFileSync(`${ROOT}${rel}`, 'utf8');
const def = JSON.parse(read('host/schema/page.schema.json'))['$defs'].job_stopped;
const fields = new Set(Object.keys(def.properties));

test('the schema definition names the type and the fields the host sends (type, message, job, stage, written, revs)', () => {
  assert.equal(def.properties.type.const, 'job_stopped');
  assert.deepEqual([...def.required].sort(), ['job', 'message', 'stage', 'type', 'written']);
  assert.equal(def.additionalProperties, false);
});

test('the link dispatches job_stopped to onJobStopped, and start.js routes it to the page event', () => {
  assert.match(read('web/control/link.js'), /m\.type === 'job_stopped'\) onJobStopped\(m\)/);
  assert.match(read('web/control/start.js'), /onJobStopped: \(m\) => ui\?\.event\(m\)/);
});

test('the registry gives job_stopped to the Calibrate window, and page.js binds that window\'s event', () => {
  assert.match(read('web/control/window/registry.js'), /calibrate: \{ owns: \['cal', 'calrun', 'cal-', 'job_stopped'\]/);
  assert.match(read('web/control/page.js'), /calibrate: \{ status: calib\.status[^\n]*event: \(m\) => calib\.stopped\(m\)/);
});

test('every field the card reads from the message is in the schema', () => {
  const job = read('web/control/calibrate/job.js');
  const reads = new Set([...job.matchAll(/\bm\.(\w+)/g)].map((x) => x[1]));
  assert.ok(reads.size >= 4, `the card reads ${[...reads]}`);
  const unknown = [...reads].filter((f) => !fields.has(f));
  assert.deepEqual(unknown, [], `the card reads fields the schema lacks: ${unknown}`);
});
