// The timing guard (Phase 7): every wait the page starts takes its length from web/control/policy.js, the one table of the page's time
// constants. The walker (acorn) reads each page module under web/control and fails on:
//   1 a delay written as a number: the delay argument of setTimeout / setInterval (or of an injected later / every, or the in-flight
//     store's after(ms, fn)) that is a literal (0 too) or holds a non-zero literal. A clamp Math.max(0, …) passes; a delay computed from a
//     variable (a remaining wait, a parameter) passes, and that variable's own declaration is checked by rule 2.
//   2 a timing constant outside policy.js: a declaration, a default parameter or an object key with a numeric value (not 0) whose name is a
//     timing name: UPPER_CASE with a timing word (MS, DELAY, POLL, HOLD, STALL, LATE, GAP, SHOT, SEND, BEAT, WINDOW, ADOPT, PREVIEW, FAST,
//     HOVER, TOAST, SAY, ALARM, ARM, TIMEOUT, WAIT), camelCase with ms / delay / timeout / wait. A constant built from literals only
//     (1000 / 30) counts; a unit conversion over a host value (1000 * s) does not.
//   3 a raw timer used as a value, or through window / globalThis / self: setTimeout / setInterval read as a value, aliased, destructured,
//     or called as window.setTimeout. Only a bare call (rule 1 checks its delay) and a default parameter (the injectable clock: later = setTimeout)
//     are allowed.
//   4 a computed callee on window / globalThis / self (window[k](…)), which hides which timer it is.
// Limits, stated: rules 1 and 2 read the names the code writes; a delay passed through three helpers is not traced.
import assert from 'node:assert/strict';
import { readdirSync, readFileSync, statSync } from 'node:fs';
import { join, relative } from 'node:path';
import { fileURLToPath } from 'node:url';
import test from 'node:test';
import { parse } from 'acorn';

const CONTROL = fileURLToPath(new URL('../web/control/', import.meta.url));
// the timer globals: only policy.js may name them (its after / every / clear are the page's timer calls)
const TIMERS = new Set(['setTimeout', 'setInterval', 'clearTimeout', 'clearInterval']);
const GLOBALS = new Set(['window', 'globalThis', 'self']);
// the stems of a duration, period, span or rate in time: a name with one of these words that holds a number is a time unless its entry says otherwise
const UPPER_WORDS = new Set(['MS', 'DELAY', 'POLL', 'HOLD', 'STALL', 'LATE', 'GAP', 'SHOT', 'SEND', 'BEAT', 'WINDOW', 'ADOPT', 'PREVIEW', 'FAST',
  'HOVER', 'TOAST', 'SAY', 'ALARM', 'ARM', 'TIMEOUT', 'WAIT', 'S', 'SEC', 'SPAN', 'PERIOD', 'FADE', 'PULSE', 'TTL', 'REST', 'LAG', 'INTERVAL',
  'LOOP', 'CHARGE', 'EASE', 'FLICK']);
// the names a timing word does not make a wait: a fraction, a layout figure (the reason is the entry's)
const ALLOW = [
  { file: 'compare/twin.js', name: 'GAP', why: 'a fraction of the machine width between the two machines (0.1), not a time' },
  { file: 'disturb/gloop.js', name: 'MIN_SPAN', why: 'a peak-to-peak amplitude of the hand stream (0.15 of its cap), not a time span' },
  { file: 'disturb/draw.js', name: 'span', why: 'the hit ring\'s scale in px (6 + span × k), not a time: the fade is PULSE' },
  { file: 'compare/window.js', name: 's', why: 'a window size key (sizes s/m), not a time' },
  { file: 'panels/drives.js', name: 'LAG_SCALE', why: 'a crank lag bar\'s full width in degrees, not a time' },
];
const CAMEL_WORDS = new Set(['ms', 'delay', 'timeout', 'wait', 'sec', 'span', 'period', 'fade', 'pulse', 'ttl', 'rest', 'lag', 'interval', 'loop', 'charge', 'ease']);

const words = (name) => name.replace(/([a-z0-9])([A-Z])/g, '$1_$2').split(/[_$]+/).filter(Boolean);
// camelCase: a timing word, or a trailing S after another word (holdS); a bare key s is a window size (sizes: { s, m, l }), not a time
const isTimingName = (name) => (/^[A-Z0-9_]+$/.test(name) ? words(name).some((w) => UPPER_WORDS.has(w))
  : words(name).some((w) => CAMEL_WORDS.has(w.toLowerCase())) || (words(name).length > 1 && words(name).at(-1).toLowerCase() === 's'));
const propName = (m) => (m.computed ? (m.property.type === 'Literal' ? String(m.property.value) : null) : m.property.name);
const isNode = (v) => v && typeof v === 'object' && typeof v.type === 'string';
const anyChild = (n, pred) => Object.keys(n).some((k) => {
  if (k === 'type' || k === 'loc') return false;
  const v = n[k];
  return Array.isArray(v) ? v.some((c) => isNode(c) && pred(c)) : isNode(v) && pred(v);
});
const hasNonZero = (n) => (n.type === 'Literal' ? typeof n.value === 'number' && n.value !== 0 : anyChild(n, hasNonZero));
// a number written as a constant: a non-zero literal, or a binary of literals only (1000 / 30); a unit conversion over a host value is not one
const literalsOnly = (n) => (n.type === 'Literal' ? typeof n.value === 'number' : n.type === 'BinaryExpression' && literalsOnly(n.left) && literalsOnly(n.right));
const pureNumber = (n) => !!n && ((n.type === 'Literal' && typeof n.value === 'number' && n.value !== 0)
  || (n.type === 'BinaryExpression' && literalsOnly(n) && !hasZeroOnly(n)));
const hasZeroOnly = (n) => (n.type === 'Literal' ? n.value === 0 : n.type === 'BinaryExpression' && (hasZeroOnly(n.left) || hasZeroOnly(n.right)));
// a delay that writes a number: any numeric literal in it, 0 included (a wait written as 0 is still a number), except the 0 of a clamp:
// Math.max(0, …) and Math.min(…) take a bound, not a wait
const clampZero = (n) => n.type === 'CallExpression' && n.callee.type === 'MemberExpression' && n.callee.object.name === 'Math' && ['max', 'min'].includes(n.callee.property.name);
const writesNumber = (d) => {
  if (d.type === 'Literal') return typeof d.value === 'number';
  if (clampZero(d)) return d.arguments.some((a) => (a.type === 'Literal' ? a.value !== 0 && typeof a.value === 'number' : writesNumber(a)));
  return anyChild(d, (c) => writesNumber(c) || (c.type === 'Literal' && typeof c.value === 'number'));
};

// the hits of one module: { kind, line, what }
export function timingHits(src) {
  const hits = [];
  const ast = parse(src, { ecmaVersion: 'latest', sourceType: 'module', locations: true });
  const at = (n, kind, what) => hits.push({ kind, line: n.loc.start.line, what });
  const visit = (n, parent, key) => {
    if (!n || typeof n.type !== 'string') return;
    const isCallee = parent?.type === 'CallExpression' && key === 'callee';
    if (n.type === 'CallExpression') {
      const c = n.callee;
      const timerCall = (c.type === 'Identifier' && TIMERS.has(c.name)) || (c.type === 'MemberExpression' && TIMERS.has(propName(c) ?? ''));
      const injected = c.type === 'Identifier' && (c.name === 'later' || c.name === 'every');
      const policyCall = c.type === 'MemberExpression' && c.object.type === 'Identifier' && c.object.name === 'policy' && ['after', 'every'].includes(propName(c));
      const afterCall = c.type === 'MemberExpression' && c.object.name !== 'policy' && propName(c) === 'after' && n.arguments.length === 2;
      if (c.type === 'MemberExpression' && c.computed && c.object.type === 'Identifier' && GLOBALS.has(c.object.name) && c.property.type !== 'Literal') at(n, 'computed-callee', `${c.object.name}[…](…)`);
      if (timerCall || injected || afterCall || policyCall) {
        const delay = afterCall ? n.arguments[0] : n.arguments[1];
        if (delay && writesNumber(delay)) at(n, 'delay-literal', 'a delay written as a number');
      }
    }
    if (n.type === 'Identifier' && TIMERS.has(n.name) && !isCallee
      && !(parent?.type === 'MemberExpression' && key === 'property')) at(n, 'raw-reference', n.name);
    if (n.type === 'MemberExpression' && TIMERS.has(propName(n) ?? '')) {
      if (GLOBALS.has(n.object.name ?? '') || !isCallee) at(n, 'raw-reference', `.${propName(n)}`);
    }
    if (n.type === 'VariableDeclarator' && n.id.type === 'Identifier' && isTimingName(n.id.name) && n.init && pureNumber(n.init)) at(n, 'timing-const', n.id.name);
    if (n.type === 'AssignmentPattern' && n.left.type === 'Identifier' && isTimingName(n.left.name) && pureNumber(n.right)) at(n, 'timing-const', n.left.name);
    if (n.type === 'Property' && !n.computed && n.key.type === 'Identifier' && isTimingName(n.key.name) && pureNumber(n.value)) at(n, 'timing-const', n.key.name);
    for (const k of Object.keys(n)) {
      if (k === 'type' || k === 'loc') continue;
      const v = n[k];
      if (Array.isArray(v)) v.forEach((c) => visit(c, n, k));
      else if (isNode(v)) visit(v, n, k);
    }
  };
  visit(ast, null, null);
  return hits;
}

function files(dir, out = []) {
  for (const name of readdirSync(dir)) {
    const p = join(dir, name);
    if (statSync(p).isDirectory()) files(p, out);
    else if (name.endsWith('.js') && name !== 'policy.js') out.push(p);
  }
  return out;
}

export function timingFindings(rel, src) {
  return timingHits(src).map((h) => `${rel}:${h.line} [${h.kind}] ${h.what}`);
}

test('the page starts no timer with a written delay, and no timing constant lives outside policy.js', () => {
  const found = files(CONTROL).flatMap((f) => timingFindings(relative(CONTROL, f), readFileSync(f, 'utf8')))
    .filter((line) => !ALLOW.some((a) => line.startsWith(a.file + ':') && line.endsWith(a.name)));
  assert.deepEqual(found, [], 'a wait comes from policy.js (add the entry with its reason; a remaining wait may be computed from it)');
});

// The self-check: each mutant is caught by its rule (kind), each look-alike passes. The guard is only as good as these rows.
const MUTANTS = [
  ['setTimeout(paint, 300);', 'delay-literal'],
  ['setTimeout(paint, 0);', 'delay-literal'],
  ['setInterval(poll, 1000 / 30);', 'delay-literal'],
  ['later(paint, 250);', 'delay-literal'],
  ['every(renew, renewMs / 4);', 'delay-literal'],
  ['clk.after(3000, end);', 'delay-literal'],
  ['setTimeout(paint, 2 * 500);', 'delay-literal'],
  ['const ms = 300; setTimeout(paint, ms);', 'timing-const'],
  ['const POLL_MS = 1500;', 'timing-const'],
  ['const GAP_MS = 1000 / 30;', 'timing-const'],
  ['const MAX_DELAY = 0.25;', 'timing-const'],
  ['function f({ stallMs = 15000 } = {}) { return stallMs; }', 'timing-const'],
  ['const cfg = { holdMs: 350 };', 'timing-const'],
  ['window.setTimeout(paint, 5);', 'raw-reference'],
  ['policy.after(paint, 300);', 'delay-literal'],
  ['policy.every(poll, 2 * 500);', 'delay-literal'],
  ['const c = clearInterval; c(t);', 'raw-reference'],
  ['window.clearTimeout(t);', 'raw-reference'],
  ['function make(later = setTimeout) { return later; }', 'raw-reference'],
  ['const { clearTimeout: ct } = globalThis; ct(t);', 'raw-reference'],
  ['const k = "clearInterval"; globalThis[k](t);', 'computed-callee'],
  ['self["setTimeout"](paint, 5);', 'delay-literal'],
  ['globalThis.setInterval(poll, ms);', 'raw-reference'],
  ["window['setTimeout'](paint, 5);", 'delay-literal'],
  ['window[k](paint, ms);', 'computed-callee'],
  ['setTimeout(paint, unclear ? policy.desk.relayout : 0);', 'delay-literal'],
  ['setTimeout(paint, Math.max(0, 300));', 'delay-literal'],
  ['function settler(ms = 300) { return ms; }', 'timing-const'],
  ['const SHOT_MS = 29;', 'timing-const'],
  ['const LOOP_S = 20;', 'timing-const'],
  ['export const CHARGE_S = 1.2;', 'timing-const'],
  ['export const SPAN_MAX = 60;', 'timing-const'],
  ['export const LAG_FADE = 0.1;', 'timing-const'],
  ['const PULSE = 450;', 'timing-const'],
  ['const LOOP_REST = 0.5;', 'timing-const'],
  ['const MIN_SPAN = 60;', 'timing-const'],
  ['const holdS = 1;', 'timing-const'],
  ['const cfg = { fadeS: 0.1 };', 'timing-const'],
  ['function makeFeed(span = 6) { return span; }', 'timing-const'],
  ['const ttl = { ttl: 2 };', 'timing-const'],
  ['const FLICK = 0.6;', 'timing-const'],
  ['const t = setTimeout; t(paint, ms);', 'raw-reference'],
  ['const { setTimeout: st } = window;', 'raw-reference'],
];
const LOOKALIKES = [
  ['setTimeout(paint, policy.inflight.ask);', null],
  ['later(paint, policy.notice.arm);', null],
  ['setTimeout(flush, wait);', null],
  ['clk.after(Math.max(0, policy.inflight.planning - (clk.now() - t0)), end);', null],
  ['policy.after(paint, policy.inflight.ask); policy.clear(handle);', null],
  ['const handle = policy.every(poll, wait);', null],
  ['const wait = sentAt + policy.target.gap - now();', null],

  ['function f(ms = 0) { return ms; }', null],
  ['const gapSize = 8; const ITEMS = 5; const ANSWER = 42;', null],
  ['const scale = 1000 * (m.leaseRenewS ?? 1);', null],
  ['rest.every((x) => x > 1);', null],
  ['const sizes = { s: 250, m: 286 };', null],
  ['const CHARGED = 2; const SPANNER = 3;', null],
  ['const sheet = { flickPx: 0.6, detents: 3 };', null],
  ['const ratio = 1000 * (x ?? 1);', null],
];

test('the guard catches every mutant and passes every look-alike (the self-check)', () => {
  for (const [src, kind] of MUTANTS) {
    const kinds = timingHits(src).map((h) => h.kind);
    assert.ok(kinds.includes(kind), `mutant not caught as ${kind}: ${src} (got ${kinds})`);
  }
  for (const [src] of LOOKALIKES) {
    assert.deepEqual(timingHits(src).map((h) => h.kind), [], `look-alike flagged: ${src}`);
  }
});

test('policy.notice.arm is the kit\'s ARM_MS (the two-press window), so a press arms for the same time on the page and in the kit', async () => {
  const { ARM_MS } = await import('../web/control/ui.js');
  const { policy } = await import('../web/control/policy.js');
  assert.equal(policy.notice.arm, ARM_MS);
});
