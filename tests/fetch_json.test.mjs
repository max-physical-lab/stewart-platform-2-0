// The one HTTP wrapper (web/shared/fetch.js): every page's JSON read goes through it, so a host refusal is
// quoted the host's way ({error} or {message}) whichever page asked, and an unanswered status still says HTTP <n>.
import assert from 'node:assert/strict';
import test from 'node:test';
import { getJson, unwrap } from '../web/shared/fetch.js';

const res = (ok, status, body) => ({ ok, status, json: () => (body instanceof Error ? Promise.reject(body) : Promise.resolve(body)) });

test('an ok answer is the parsed body', async () => {
  assert.deepEqual(await unwrap(res(true, 200, { hubs: [] })), { hubs: [] });
  globalThis.fetch = async () => res(true, 200, { hubs: [] });
  assert.deepEqual(await getJson('/api/hubs'), { hubs: [] });
});

test('a refusal throws the host words, {error} or {message} alike', async () => {
  await assert.rejects(unwrap(res(false, 400, { error: 'bad pose' })), /^Error: bad pose$/);
  await assert.rejects(unwrap(res(false, 409, { message: 'wrong kind' })), /^Error: wrong kind$/);
});

test('when both are sent, the sentence wins over the machine code (playframe sends both)', async () => {
  await assert.rejects(
    unwrap(res(false, 404, { error: 'no_run', message: "run 'x': there is no such recording on this hub" })),
    /^Error: run 'x': there is no such recording on this hub$/,
  );
});

test('a refusal with no words (or no JSON body) throws HTTP <status>, plus the hint when given', async () => {
  await assert.rejects(unwrap(res(false, 500, {})), /^Error: HTTP 500$/);
  await assert.rejects(unwrap(res(false, 500, new SyntaxError('no json'))), /^Error: HTTP 500$/);
  await assert.rejects(unwrap(res(false, 500, new SyntaxError('no json')), ' (hint)'), /^Error: HTTP 500 \(hint\)$/);
});

test('an ok answer that is not JSON is an error, never a silent null', async () => {
  await assert.rejects(unwrap(res(true, 200, new SyntaxError('no json'))), /not JSON/);
});

test('an ok JSON null is the value null, not "not JSON"', async () => {
  assert.equal(await unwrap(res(true, 200, null)), null);
});
