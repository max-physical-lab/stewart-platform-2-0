// The notice guard (Phase 3c): feedback under web/control goes through notice/ (its five forms). The AST walk (acorn) of every page module
// judges three things, and a hit outside notice/ fails:
//   1 a live region by hand: a role of 'status' or 'alert' (an object's role key, or setAttribute('role', …)), or an aria-live attribute.
//     Only notice/index.js sets a message's role (setRole, liveNode). Other roles (group, dialog, img) are not feedback and pass.
//   2 the kit's feedback builders by name: note and progressRow imported from the ui kit (or the kit's status module). A card builds its
//     line with inlineNote, its progress with progress, its reason with reasonLine (notice/index.js). busyAnnounce stays: it is the kit's
//     one announcer (form 3), re-exported through ui.js.
//   3 a timer that carries a message: setTimeout / setInterval named outside notice/ is a ratchet. Each file has an exact count and a reason
//     (ALLOW_TIMERS); a new timer, or one more in a file, fails. A feedback message's timer is notice's (show's ms); the ratchet keeps the
//     rest from growing until Phase 7 moves the page's timers into policy.js.
// The guard is exact: a self-check below flags each form in a sample and passes its look-alikes (a role on a non-feedback element, an
// identifier named note that is not the kit's import). The walk is over the real page modules (web/control, except notice/).
import assert from 'node:assert/strict';
import { readdirSync, readFileSync, statSync } from 'node:fs';
import { join, relative } from 'node:path';
import { fileURLToPath } from 'node:url';
import test from 'node:test';
import { parse } from 'acorn';

const CONTROL = fileURLToPath(new URL('../web/control/', import.meta.url));
const LIVE_ROLES = new Set(['status', 'alert']);
// the kit's feedback builders a card must not import (notice/index.js wraps them)
const KIT_FEEDBACK = new Set(['note', 'progressRow']);
// a timer outside notice/ that is not a message's timer: the file, its exact count and the reason it is there (a ratchet: fewer is fine,
// more fails)
const ALLOW_TIMERS = {
  'calibrate/history.js': { n: 1, why: 'the Restore two-press arming\'s revert (a button\'s own state word, 3 s): Phase 7 moves it into policy.js' },
  'calibrate/panel.js': { n: 1, why: 'the calibration poll (POLL_MS, an interval of reads, not a message)' },
  'calibrate/vision.js': { n: 2, why: 'the vision read\'s fast repeat and the revoked blob URL (a timer for a read and for memory, not a message)' },
  'catch/pitcher.js': { n: 1, why: 'the aim preview\'s debounce (PREVIEW_MS): a command timer, not a message' },
  'disturb/gesture.js': { n: 2, why: 'the gesture\'s batch flush and its hold beat (commands at a pace, not messages)' },
  'hubswitch.js': { n: 1, why: 'the hub poll (every: setInterval, a default parameter): a read, not a message' },
  'lease.js': { n: 2, why: 'the lease renewal interval and its later (the lease\'s own clock, a default parameter)' },
  'loader.js': { n: 1, why: 'the loader poll (POLL_MS): the start-up progress is redrawn, its words are the loader\'s' },
  'pose.js': { n: 1, why: 'the adopt-ask timer (ADOPT_MS): a command timer for the target, not a message' },
  'power.js': { n: 1, why: 'the default `later` of the two-press arming (ARM_MS): the arming\'s clock, the kit\'s arming() shape' },
  'refusals.js': { n: 1, why: 'the Stream refusal\'s judge after its frame (LATE_MS): a refusal\'s timing, judged then routed through its owner' },
  'proto/inflight.js': { n: 1, why: 'the in-flight store\'s lapse clock (policy.inflight): the wait, not a message (its end is a state)' },
  'target.js': { n: 1, why: 'the default `later` of the target\'s timers (a parameter): the target\'s own clock' },
  'win/desk.js': { n: 1, why: 'the layout queue (a frame\'s coalescing timer), not a message' },
};

function files(dir, out = []) {
  for (const name of readdirSync(dir)) {
    const p = join(dir, name);
    if (statSync(p).isDirectory()) { if (name !== 'notice') files(p, out); }
    else if (name.endsWith('.js')) out.push(p);
  }
  return out;
}

// the walk: every node in the tree, each once (acorn's nodes are plain objects with a type)
function* nodes(n) {
  if (!n || typeof n.type !== 'string') return;
  yield n;
  for (const k of Object.keys(n)) {
    if (k === 'type') continue;
    const v = n[k];
    if (Array.isArray(v)) for (const c of v) yield* nodes(c);
    else if (v && typeof v === 'object' && typeof v.type === 'string') yield* nodes(v);
  }
}

const keyOf = (p) => (p.key.type === 'Identifier' ? p.key.name : p.key.value);
const strOf = (v) => (v && v.type === 'Literal' && typeof v.value === 'string' ? v.value : null);

// the hits in one module: [{kind, line, what}]
export function hitsOf(src) {
  const ast = parse(src, { ecmaVersion: 'latest', sourceType: 'module', locations: true });
  const hits = [];
  const at = (n, kind, what) => hits.push({ kind, line: n.loc.start.line, what });
  for (const n of nodes(ast)) {
    if (n.type === 'Property' && !n.computed) {
      const k = keyOf(n);
      if (k === 'role' && LIVE_ROLES.has(strOf(n.value))) at(n, 'role', `role: '${strOf(n.value)}'`);
      if (k === 'aria-live') at(n, 'aria-live', 'aria-live');
    }
    if (n.type === 'CallExpression' && n.callee.type === 'MemberExpression' && n.callee.property.name === 'setAttribute') {
      const name = strOf(n.arguments[0]), val = strOf(n.arguments[1]);
      if (name === 'role' && LIVE_ROLES.has(val)) at(n, 'role', `setAttribute('role', '${val}')`);
      if (name === 'aria-live') at(n, 'aria-live', 'setAttribute aria-live');
    }
    if (n.type === 'ImportDeclaration' && /(^|\/)ui(\/index)?\.js$|hwc\/ui\//.test(n.source.value) && !/busy/.test(n.source.value)) {
      for (const s of n.specifiers) if (s.type === 'ImportSpecifier' && KIT_FEEDBACK.has(s.imported.name)) at(s, 'kit-feedback', `import ${s.imported.name}`);
    }
    if (n.type === 'ImportDeclaration' && /hwc\/ui\/status\.js$/.test(n.source.value)) at(n, 'kit-feedback', `import from ${n.source.value}`);
    if (n.type === 'Identifier' && (n.name === 'setTimeout' || n.name === 'setInterval')) at(n, 'timer', n.name);
  }
  return hits;
}

// the judge over the real modules: every hit outside notice/ is a finding (roles, aria-live, kit builders), timers are the ratchet
function findings() {
  const out = [];
  const timers = {};
  for (const f of files(CONTROL)) {
    const rel = relative(CONTROL, f);
    for (const h of hitsOf(readFileSync(f, 'utf8'))) {
      if (h.kind !== 'timer') out.push(`${rel}:${h.line} [${h.kind}] ${h.what}`);
      else timers[rel] = (timers[rel] ?? 0) + 1;
    }
  }
  for (const [rel, n] of Object.entries(timers)) {
    const allowed = ALLOW_TIMERS[rel]?.n ?? 0;
    if (n > allowed) out.push(`${rel} [timer] ${n} timers, ${allowed} allowed: a message's timer is notice's (show's ms)`);
  }
  return out;
}

test('the page modules put a message in a live region only through notice/ (no role, aria-live or kit note / progressRow)', () => {
  assert.deepEqual(findings(), [], 'a feedback hit outside notice/: route it through inlineNote, progress, notice, liveNode or reasonLine');
});

test('the timer ratchet: each file names its timers and their reasons; no reason is empty; no entry is stale', () => {
  const timers = {};
  for (const f of files(CONTROL)) {
    const rel = relative(CONTROL, f);
    const n = hitsOf(readFileSync(f, 'utf8')).filter((h) => h.kind === 'timer').length;
    if (n) timers[rel] = n;
  }
  for (const [rel, { n, why }] of Object.entries(ALLOW_TIMERS)) {
    if (n === 0) continue;
    assert.ok(why.length >= 30, `${rel}: a reason of 30+ characters`);
    assert.equal(timers[rel] ?? 0, n, `${rel}: its timer count is ${timers[rel] ?? 0}, the allowance says ${n}: update the entry (a stale count fails)`);
  }
});

test('the guard flags each form in a sample and passes its look-alikes', () => {
  const flagged = (src) => hitsOf(src).map((h) => h.kind);
  assert.deepEqual(flagged("el('p', { role: 'status' })"), ['role']);
  assert.deepEqual(flagged("el('p', { role: 'alert', hidden: '' })"), ['role']);
  assert.deepEqual(flagged("n.setAttribute('role', 'alert')"), ['role']);
  assert.deepEqual(flagged("el('p', { 'aria-live': 'polite' })"), ['aria-live']);
  assert.deepEqual(flagged("n.setAttribute('aria-live', 'assertive')"), ['aria-live']);
  assert.deepEqual(flagged("import { button, note } from '../ui.js';"), ['kit-feedback']);
  assert.deepEqual(flagged("import { progressRow } from 'hwc/ui/index.js';"), ['kit-feedback']);
  assert.deepEqual(flagged("import { x } from 'hwc/ui/status.js';"), ['kit-feedback']);
  assert.deepEqual(flagged("setTimeout(() => {}, 5)"), ['timer']);
  // look-alikes: a group, dialog or img role is not feedback; a note from notice is the page's; busyAnnounce is the kit's announcer
  assert.deepEqual(flagged("el('div', { role: 'group' })"), []);
  assert.deepEqual(flagged("el('div', { role: 'dialog', 'aria-label': 'commands' })"), []);
  assert.deepEqual(flagged("el('svg', { role: 'img' })"), []);
  assert.deepEqual(flagged("import { inlineNote } from './notice/index.js'; inlineNote(1);"), []);
  assert.deepEqual(flagged("import { busyAnnounce, button } from './ui.js';"), []);
  assert.deepEqual(flagged("const role = 'status'; const note = 1;"), [], 'a variable named role is not a role attribute');
});
