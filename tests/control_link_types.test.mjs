// The host-to-page message types by name: every {"type": "<literal>"} the host sends to a page has a branch in
// web/control/link.js, or an allow-list entry here with the reason no page reads it. Message shapes (hello and
// frame keys) are checked in tests/test_page_contract.py; this file checks names only. Sends built from a variable (verbs.refusal's refused,
// calreads' cal and calrun, hwc's hello and warming) are outside the scan; hwc's hello reaches the page through makeHwcLink's onHello, warming and the rest are dispatched in web/control/link.js.
import assert from 'node:assert/strict';
import { readFileSync, readdirSync, statSync } from 'node:fs';
import test from 'node:test';
import { fileURLToPath } from 'node:url';

const ROOT = fileURLToPath(new URL('../', import.meta.url));
const read = (rel) => readFileSync(`${ROOT}${rel}`, 'utf8');

// the host's outbound paths: the served machine's hub (host/served, host/server.py, the frame and hello builders) and the emulated
// hub's world wire (host/emu/emuworld.py, host/emu/), and the wall's replies to the page (host/safety/guard.py)
const SCOPE = ['host/served', 'host/emu', 'host/server.py', 'host/session/hostframe.py', 'host/emu/emuworld.py', 'host/safety/guard.py'];

function pyFiles(rel) {
  const p = `${ROOT}${rel}`;
  if (statSync(p).isFile()) return [rel];
  return readdirSync(p).sort().flatMap((n) => pyFiles(`${rel}/${n}`)).filter((f) => f.endsWith('.py'));
}

// the link's own dispatch: `m.type === 'name'` in web/control/link.js
const dispatched = new Set([...read('web/control/link.js').matchAll(/\bm\.type === '([A-Za-z_]+)'/g)].map((m) => m[1]));

// the sent names: `"type": "name"` as a literal, with the files that send each
const sent = new Map();
for (const rel of SCOPE) {
  for (const f of pyFiles(rel)) {
    for (const m of read(f).matchAll(/["']type["']\s*:\s*["']([A-Za-z_]+)["']/g)) {
      if (!sent.has(m[1])) sent.set(m[1], new Set());
      sent.get(m[1]).add(f);
    }
  }
}

// client-only: sent to the page's socket but read by no page. Each names where it is sent and why no page needs it.
const CLIENT_ONLY = {
  fw: 'the answer to a host client\'s `fw` command: host/client/api.py takes it by its cli- id; no page sends `fw` (realcmd.py:84)',
  esp: 'the answer to a host client\'s `esp` command (send, flash, lines): host/client/api.py takes it by its cli- id; no page sends `esp` (host/served/realcmd.py esp)',
  ladder: 'the answer to a host client\'s `ladder` command: host/client/api.py takes it by its cli- id; no page sends `ladder` (realcmd.py:89)',
  fatal: 'the hub\'s own signal: hwc.serve.app closes every page\'s socket at it, so no page reads it; the error with fatal: true that follows is the page\'s word (reallive.py:232)',
  trial: 'the end of a trial a client started with `mode … --secs`: host/client/trial.py reads it; no page starts one',
  job_stopped: 'what a Stop ended of a calibration job a client started (fit, lens.record, record): the client reads it, no page starts one',
  job: 'the answer to a client\'s `job` command, one Move\'s record or the newest: host/client/asks.py reads it; no page asks for it',
  park: 'the answer to a client\'s `park` with `after`, how long a hold waits before it parks: host/client/keeper.py reads it; the page\'s Park has no `after`',
  sense: 'host/served/realsense.py replies to the requesting client; host/client/asks.py handles the snapshot and no page requests it',
};
// taken by the line itself, not by a page branch: hwc's link (hwc/web/operator/link.js) takes every frame and hands it to the pacer (makeHandOn)
const LINE_OWNED = { frame: 'the hwc line takes frames (hwc/operator/link.js), which go to the pacer; web/control/link.js has no branch for them' };

test('the scan finds the sends it must (an empty or broken scan would pass every other check)', () => {
  for (const t of ['frame', 'error', 'trial', 'ended', 'recorded', 'planned', 'readiness']) assert.ok(sent.has(t), `no literal send of ${t}`);
  assert.ok(dispatched.size >= 10, `link.js dispatch found ${dispatched.size} names`);
});

test('every type the host sends to a page has a branch in link.js or a client-only allow-list entry', () => {
  const unhandled = [...sent.keys()].filter((t) => !dispatched.has(t) && !(t in CLIENT_ONLY) && !(t in LINE_OWNED));
  assert.deepEqual(unhandled, [], `sent to pages with no branch in web/control/link.js: ${unhandled.map((t) => `${t} (${[...sent.get(t)].join(', ')})`).join('; ')}`);
});

test('the allow-list is exact: each entry is sent by the host, has a reason, and has no page branch (a handled type leaves the list)', () => {
  for (const [t, reason] of Object.entries(CLIENT_ONLY)) {
    assert.ok(sent.has(t), `${t} is allow-listed but no host file sends it`);
    assert.ok(reason.length > 20, `${t}: the reason is missing`);
    assert.ok(!dispatched.has(t), `${t} has a page branch now: remove it from the allow-list`);
  }
});
