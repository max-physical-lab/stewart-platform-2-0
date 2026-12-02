// The notice guard (Phase 3c): feedback under web/control goes through notice/ (its five forms). The walker (control_notice_walk.mjs, acorn)
// judges every page module outside notice/, and a hit fails:
//   1 a live region by hand: a role of 'status' or 'alert' written any way the walker can see: an object's role key (a literal, a conditional
//     or logical whose branch may be live, or a computed value), `x.role = …`, `x.ariaLive = …`, `x[k] = 'alert'`, setAttribute with a live
//     role or aria-live (any computed attribute name counts), innerHTML / outerHTML / insertAdjacentHTML whose markup says role= or aria-live.
//     Only notice/index.js sets a message's role (setRole, liveNode). Other roles (group, dialog, img) are not feedback and pass.
//   2 the kit's feedback builders: note and progressRow, imported by name or read from a namespace import (import * as ui; ui.note()).
//     A card builds its line with inlineNote, its progress with progress, its reason with reasonLine (notice/index.js). busyAnnounce stays.
//   3 a timer: every reference to setTimeout / setInterval (a call or a default parameter) is a site. The ratchet is per site: each site is
//     its file and enclosing function, with the purpose recorded in ALLOW_TIMERS; a site that is not recorded, a recorded site that is gone,
//     or a timer whose callback writes a message (a text, a hidden flag, a notice-like call: notice's show(ms) is the form) fails.
// Limits, stated: the walker reads the code as written; it does not follow a role string built by a helper in another module (a helper that
// returns a role is a helper's hit only if it is written in the page module). The self-check below pins each mutant and each look-alike.
import assert from 'node:assert/strict';
import { readdirSync, readFileSync, statSync } from 'node:fs';
import { join, relative } from 'node:path';
import { fileURLToPath } from 'node:url';
import test from 'node:test';
import { hitsOf } from './control_notice_walk.mjs';

const CONTROL = fileURLToPath(new URL('../web/control/', import.meta.url));
// each timer site outside notice/: its file, the enclosing function and the purpose (one entry per site; a timer's message, if any, is notice's)
const ALLOW_TIMERS = {
  'calibrate/panel.js': [{ fn: 'poll', why: 'the calibration poll (POLL_MS): a read interval, not a message' }],
  'calibrate/vision.js': [
    { fn: 'save', why: 'the revoke of a saved frame\'s blob URL (memory, 0 ms): not a message' },
    { fn: 'update', why: 'the vision read\'s fast repeat while the host is busy (FAST_MS): a read, the progress is redrawn by the row' },
  ],
  'catch/pitcher.js': [{ fn: 'ask', why: 'the aim preview\'s debounce (PREVIEW_MS): a command timer, not a message' }],
  'disturb/gesture.js': [
    { fn: 'stream', why: 'the gesture\'s hold beat (BEAT_MS): a command at a pace, not a message' },
    { fn: 'startDrag', why: 'the gesture\'s batch flush (wait): commands at a pace, not messages' },
  ],
  'hubswitch.js': [{ fn: 'hubSwitch', why: 'the hub poll (every: setInterval, a default parameter): a read, not a message' }],
  'lease.js': [
    { fn: 'makeLease', why: 'the lease renewal interval (the lease\'s own clock, a default parameter)' },
    { fn: 'makeLease', why: 'the lease\'s later (a default parameter): the lease\'s clock for the renewal due time' },
  ],
  'loader.js': [{ fn: '<module>', why: 'the loader poll (POLL_MS): the start-up progress is redrawn, its words are the loader\'s' }],
  'pose.js': [{ fn: 'adopt', why: 'the adopt-ask timer (ADOPT_MS): a command timer for the target, not a message' }],
  'power.js': [{ fn: 'powerCard', why: 'the default `later` of the two-press arming (ARM_MS): the arming\'s clock, the kit\'s arming() shape' }],
  'proto/inflight.js': [{ fn: 'after', why: 'the in-flight store\'s lapse clock (policy.inflight): the wait, not a message (its end is a state)' }],
  'refusals.js': [{ fn: 'refused', why: 'the Stream refusal\'s judge after its frame (LATE_MS): a refusal\'s timing, judged then routed through its owner' }],
  'target.js': [{ fn: 'makeTarget', why: 'the default `later` of the target\'s timers (a parameter): the target\'s own clock' }],
  'win/desk.js': [{ fn: 'later', why: 'the layout queue (a frame\'s coalescing timer): not a message' }],
};

// each textContent write outside notice/ that is not a feedback message (a feedback message is a notice form; these are labels, data cells and
// readouts the page draws, and the emergency cues that already sit in a liveNode): the file, the enclosing function and the reason, per site
const ALLOW_TEXT = {
  'bench/gauge.js': [
    { fn: 'range', why: 'the gauge\'s numeric end labels (hi, lo): data readouts of the axis range' },
    { fn: 'range', why: 'the gauge\'s numeric end labels (hi, lo): data readouts of the axis range' },
  ],
  'calibrate/history.js': [
    { fn: 'set', why: 'the Restore button\'s label (Restore / Confirm): a control label, its arming is the kit\'s arming() and the notice timer' },
    { fn: 'set', why: 'the Restore button\'s label (Confirm, the armed state): a control label' },
    { fn: 'set', why: 'the Restore button\'s label (back to Restore after the confirm): a control label' },
  ],
  'calibrate/vision.js': [{ fn: 'paintLast', why: 'the last row\'s e-deg cell: a data cell of the table' }],
  'catch/balldash.js': [
    { fn: 'reset', why: 'the ball dashboard\'s value cells reset to the dash: data cells' },
    { fn: 'reset', why: 'the ball dashboard\'s value cell reset to the dash: a data cell' },
    { fn: 'reset', why: 'the ball dashboard\'s gap cell reset to empty: a data cell' },
    { fn: 'reset', why: 'the ball dashboard\'s mini cell reset to empty: a data cell' },
  ],
  'disturb/gweight.js': [
    { fn: 'show', why: 'the weight ghost\'s glyph: a fixed symbol of the drag' },
    { fn: 'show', why: 'the weight ghost\'s kg readout: a data readout of the drag' },
  ],
  'disturb/pins.js': [{ fn: 'frame', why: 'a pin\'s value cell: a data cell of the host frame' }],
  'lease.js': [{ fn: 'paint', why: 'the take control button\'s label (Take control / Confirm take): a control label' }],
  'library.js': [{ fn: 'update', why: 'a window\'s name in the menu: data (the window\'s title)' }],
  // the loader draws before the page code (it imports the kit\'s plumbing only, never notice/ or ui.js): its own lines, by design
  'loader.js': [
    { fn: 'render', why: 'the loader\'s current-step line (before the page code): the loader draws before notice/ exists' },
    { fn: 'render', why: 'a stage\'s detail (before the page code): the loader draws before notice/ exists' },
    { fn: 'render', why: 'a stage\'s time (before the page code): the loader draws before notice/ exists' },
  ],
  'panels/drives.js': [{ fn: 'configure', why: 'the omega axis label (ω of rpm): a data label' }],
  'panels/timeline.js': [{ fn: 'labels', why: 'a timeline row\'s label: a data label' }],
  'pause.js': [{ fn: 'paint', why: 'the pause button\'s label: a control label' }],
  'pick.js': [
    { fn: 'open', why: 'a pick row\'s name: data (the entry\'s name)' },
    { fn: 'open', why: 'a pick row\'s id and volume: data' },
    { fn: 'sync', why: 'the isolate button\'s label (Isolate / Show all): a control label' },
  ],
  'power.js': [
    { fn: 'busyOr', why: 'a control\'s label after its busy end (the word the control keeps): a control label; busyAnnounce is the announcer' },
    { fn: 'paint', why: 'the landing confirm button\'s label: a control label' },
    { fn: 'paint', why: 'a reboot button\'s label: a control label; its busy is busyAnnounce' },
    { fn: 'powerCard', why: 'the E-stop unanswered cue: the text of the assertive liveNode (the cue\'s own node, role set by liveNode)' },
  ],
  'scriptcard.js': [{ fn: 'scriptCard', why: 'the Stop unanswered cue: the text of the assertive liveNode (the cue\'s own node, role set by liveNode)' }],
  'viewcube.js': [{ fn: 'viewCube', why: 'a view cube face\'s label: a fixed label' }],
  'win/desk.js': [{ fn: 'setSize', why: 'a window\'s grow glyph (⤡ / ⤢): a fixed symbol of its button' }],
};

function files(dir, out = []) {
  for (const name of readdirSync(dir)) {
    const p = join(dir, name);
    if (statSync(p).isDirectory()) { if (name !== 'notice') files(p, out); }
    else if (name.endsWith('.js')) out.push(p);
  }
  return out;
}

// the findings of one module: the hits that are never allowed, and its timer sites against its record (the same multiset of functions)
export function siteFindings(rel, hits, allowed = [], allowedText = []) {
  const out = [];
  for (const h of hits) if (h.kind !== 'timer' && h.kind !== 'text-write') out.push(`${rel}:${h.line} [${h.kind}] ${h.what}`);
  const sites = hits.filter((h) => h.kind === 'timer' || h.kind === 'timer-writes');
  for (const h of sites) if (h.kind === 'timer-writes') out.push(`${rel}:${h.line} [timer-writes] ${h.what} (in ${h.fn})`);
  const count = (xs) => xs.reduce((m, x) => m.set(x, (m.get(x) ?? 0) + 1), new Map());
  const got = count(sites.filter((h) => h.kind === 'timer').map((h) => h.fn));
  const want = count(allowed.map((a) => a.fn));
  for (const fn of new Set([...got.keys(), ...want.keys()])) {
    const g = got.get(fn) ?? 0, w = want.get(fn) ?? 0;
    if (g > w) out.push(`${rel} [timer] ${g - w} timer(s) in ${fn} not recorded in ALLOW_TIMERS (a message's timer is notice's; a new timer needs its purpose)`);
    if (g < w) out.push(`${rel} [timer] ALLOW_TIMERS records ${w - g} timer(s) in ${fn} that are gone: remove the entry`);
  }
  const texts = hits.filter((h) => h.kind === 'text-write');
  const gotT = count(texts.map((h) => h.fn)), wantT = count(allowedText.map((a) => a.fn));
  for (const fn of new Set([...gotT.keys(), ...wantT.keys()])) {
    const g = gotT.get(fn) ?? 0, w = wantT.get(fn) ?? 0;
    if (g > w) out.push(`${rel} [text] ${g - w} textContent write(s) in ${fn} not recorded in ALLOW_TEXT (a feedback message is a notice form; a label or a data cell records its reason)`);
    if (g < w) out.push(`${rel} [text] ALLOW_TEXT records ${w - g} write(s) in ${fn} that are gone: remove the entry`);
  }
  return out;
}

function findings() {
  const out = [];
  for (const f of files(CONTROL)) {
    const rel = relative(CONTROL, f);
    out.push(...siteFindings(rel, hitsOf(readFileSync(f, 'utf8')), ALLOW_TIMERS[rel] ?? [], ALLOW_TEXT[rel] ?? []));
  }
  return out;
}

test('the page modules put a message in a live region only through notice/ (roles, aria-live, kit builders, message timers)', () => {
  assert.deepEqual(findings(), [], 'a feedback hit outside notice/: route it through inlineNote, progress, notice, liveNode or reasonLine');
});

test('the timer ratchet: each site is recorded with a purpose of 30+ characters; no record is stale; no site is unrecorded', () => {
  for (const [rel, list] of Object.entries({ ...ALLOW_TIMERS, ...ALLOW_TEXT })) for (const { why } of list) assert.ok(why.length >= 30, `${rel}: a purpose of 30+ characters (${why})`);
  const stale = findings().filter((s) => s.includes('records') || s.includes('not recorded'));
  assert.deepEqual(stale, [], 'the timer sites match the record');
});

// each mutant is a page-module line a card might write; the walker must flag it (a sample: the verdict is the kind list)
const MUTANTS = [
  ["el('p', { role: 'alert' })", 'role'],
  ["el('p', { role: c ? 'alert' : 'group' })", 'role'],
  ["el('p', { role: pick(x) })", 'role'],
  ["n.role = 'alert';", 'role'],
  ["n.ariaLive = 'polite';", 'aria-live'],
  ["n.setAttribute(v, 'polite');", 'role'],
  ["n.textContent = 'saved';", 'text-write'],
  ["n.setAttribute('role', x ? 'status' : 'group');", 'role'],
  ["n.innerHTML = '<p role=\"alert\">x</p>';", 'role'],
  ["n.insertAdjacentHTML('beforeend', '<i aria-live=\"polite\"></i>');", 'role'],
  ["el('p', { 'aria-live': 'polite' })", 'aria-live'],
  ["n.setAttribute('aria-live', 'assertive');", 'aria-live'],
  ["import * as ui from '../ui.js'; ui.note(1);", 'kit-feedback'],
  ["import { note as n } from '../ui.js';", 'kit-feedback'],
  ["import { progressRow } from 'hwc/ui/index.js';", 'kit-feedback'],
  ["setTimeout(() => {}, 5);", 'timer'],
  ["function later(fn, ms) { return setTimeout(fn, ms); }", 'timer'],
  ["const f = { later: setTimeout }; const g = (a = setInterval) => a;", 'timer'],
  ["function restore() { setTimeout(() => { w.textContent = 'x'; }, 3000); }", 'timer-writes'],
  ["function arm() { setTimeout(() => done.set('restore', 'bad'), 3000); }", 'timer-writes'],
];
const LOOKALIKES = [
  "el('div', { role: 'group' })", "el('div', { role: 'dialog', 'aria-label': 'commands' })", "el('svg', { role: 'img' })",
  "const role = 'status'; const note = 1;", "const r = n.role;", "n.setAttribute('data-x', 'alert');",
  "n.innerHTML = '<p class=\"alert\">x</p>';", "el('p', { 'aria-live': 'off' })", "import { inlineNote } from './notice/index.js'; inlineNote(1);",
  "import { busyAnnounce, button } from './ui.js';", "import * as ui from '../ui.js'; ui.button('x');",
  "setTimeout(() => { target.ready = true; }, 3000);",
];

test('the guard flags each mutant and passes each look-alike', () => {
  for (const [src, kind] of MUTANTS) {
    const kinds = hitsOf(src).map((h) => h.kind);
    assert.ok(kinds.includes(kind), `mutant missed (want ${kind}): ${src} -> ${kinds.join(',') || 'none'}`);
  }
  for (const src of LOOKALIKES) assert.deepEqual(hitsOf(src).filter((h) => h.kind !== 'timer').map((h) => h.kind), [], `look-alike flagged: ${src}`);
});

test('the ratchet: a timer whose callback writes a message is flagged even at its recorded site', () => {
  const hits = hitsOf("function restore() { setTimeout(() => { w.textContent = 'x'; }, 3000); }");
  const found = siteFindings('calibrate/x.js', hits, [{ fn: 'restore', why: 'a purpose long enough to pass the length check' }]);
  assert.ok(found.some((s) => s.includes('[timer-writes]')), 'the writing timer is a finding');
});

test('the ratchet: a second timer in a recorded function is not recorded and fails', () => {
  const hits = hitsOf("function poll() { setInterval(a, 1); setInterval(b, 2); }");
  const found = siteFindings('x.js', hits, [{ fn: 'poll', why: 'one recorded timer, not two in the same function' }]);
  assert.ok(found.some((s) => s.includes('not recorded')), 'the extra timer is a finding');
});
