// The notice guard (Phase 3c): feedback under web/control goes through notice/ (its five forms). The walker (control_notice_walk.mjs, acorn)
// judges every page module outside notice/, and a hit fails:
//   1 a live region by hand: a role of 'status' or 'alert' written any way the walker can see: an object's role or aria-live key (literal,
//     computed, or a key the walker cannot read with a live value), `x.role = …`, `x.ariaLive = …`, `x[k] = 'alert'`, setAttribute / setAttributeNS
//     with a live role or aria-live (a computed name counts; a setAttribute read as a value, `.call`, counts), innerHTML / outerHTML /
//     insertAdjacentHTML whose markup may carry role= or aria-live (a non-literal markup counts), Object.assign and Object.defineProperty
//     of those keys. Only web/control/notice/role.js sets a message's role (setRole; liveNode calls it). Other roles (group, dialog, img) are not feedback.
//   2 the kit's feedback builders: note and progressRow, imported by name from any module (a re-export module too), read from a namespace import
//     (import * as x; x.note()), re-exported (export { note } from, export *). ui.js is the kit's surface and is the one re-export allowed
//     (KIT_SURFACE). busyAnnounce stays. A card builds its line with inlineNote, its progress with progress, its reason with reasonLine.
//   3 a text write: `.textContent =` and `.innerText =` (computed or dynamic keys too), `x[k] = 'words'` (a dynamic key with a words value),
//     Object.assign with textContent, replaceChildren / append / prepend / before / after with a message string, and put(node, words) (the kit's
//     text setter). A text write is recorded per site in ALLOW_TEXT by its function AND its target expression: a label written where a message
//     was (the same count) fails. A feedback message is a notice form; a label, a data cell or a readout the page draws is recorded with its reason.
//   4 a timer: every reference to setTimeout / setInterval (a call or a default parameter) is a site. The ratchet is per site: each site is
//     its file and enclosing function, with the purpose recorded in ALLOW_TIMERS; a site that is not recorded, or a recorded site that is gone,
//     fails. A deferred callback (setTimeout, setInterval, queueMicrotask, requestAnimationFrame) that writes a message (a text, a markup, a live
//     role, a hidden flag, a dynamic key, a message writer's call, a bare message-named call such as put() or showRefusal()) fails, even at its
//     recorded site: notice's show(ms) is the form.
// Limits, stated: the walker reads the code as written. It does not follow a text or a role held in a variable into a helper of another module
// (a helper's own write is the helper's hit); a dynamic-key write of a non-words value is a map's write, not a text (not flagged). The fixture
// table below (MUST_FAIL, LOOKALIKES) pins each probe that defeated the earlier guard, and each look-alike it must not flag.
import assert from 'node:assert/strict';
import { readdirSync, readFileSync, statSync } from 'node:fs';
import { join, relative } from 'node:path';
import { fileURLToPath } from 'node:url';
import test from 'node:test';
import { canonOf, hitsOf } from './control_notice_walk.mjs';
import { policy } from '../web/control/policy.js';

const CONTROL = fileURLToPath(new URL('../web/control/', import.meta.url));

// each timer site outside notice/: its file, the enclosing function and the purpose (one entry per site; a timer's message, if any, is notice's)
const ALLOW_TIMERS = {
  'policy.js': [
    { fn: 'after', why: 'the page\'s one timeout wrapper (the only raw setTimeout): every caller passes a policy delay, not a message' },
    { fn: 'every', why: 'the page\'s one interval wrapper (the only raw setInterval): every caller passes a policy delay, not a message' },
  ],
  'calibrate/panel.js': [{ fn: 'poll', why: 'the calibration poll (policy.calibrate.poll): a read interval, not a message' }],
  'calibrate/vision.js': [
    { fn: 'save', why: 'the revoke of a saved frame\'s blob URL (memory, 0 ms): not a message' },
    { fn: 'update', why: 'the vision read\'s fast repeat while the host is busy (policy.calibrate.fast): a read, the progress is redrawn by the row' },
  ],
  'catch/pitcher.js': [{ fn: 'ask', why: 'the aim preview\'s debounce (policy.pitcher.preview): a command timer, not a message' }],
  'disturb/gpacer.js': [
    { fn: 'push', why: 'the stream\'s send gap (policy.gesture.send): a command at a pace, not a message' },
    { fn: 'beat', why: 'the stream\'s hold beat (policy.gesture.beat): a command at a pace, not a message' },
  ],
  'hubswitch.js': [{ fn: 'hubSwitch', why: 'the hub poll (every: setInterval, a default parameter): a read, not a message' }],
  'lease.js': [
    { fn: 'makeLease', why: 'the lease renewal interval (the lease\'s own clock, a default parameter)' },
    { fn: 'makeLease', why: 'the lease\'s later (a default parameter): the lease\'s clock for the renewal due time' },
  ],
  'loader.js': [{ fn: '<module>', why: 'the loader poll (policy.loader.poll): the start-up progress is redrawn, its words are the loader\'s' }],
  'pose.js': [{ fn: 'adopt', why: 'the adopt-ask timer (policy.pose.adopt): a command timer for the target, not a message' }],
  'power.js': [{ fn: 'powerCard', why: 'the default `later` of the two-press arming (policy.notice.arm: the kit\'s ARM_MS window): the arming\'s clock, the kit\'s arming() shape' }],
  'proto/inflight.js': [{ fn: 'after', why: 'the in-flight store\'s lapse clock (policy.inflight): the wait, not a message (its end is a state)' }],
  'refusals.js': [{ fn: 'refused', why: 'the Stream refusal\'s judge after its frame (policy.refusals.late): a refusal\'s timing, judged then routed through its owner' }],
  'target.js': [{ fn: 'makeTarget', why: 'the default `later` of the target\'s timers (a parameter): the target\'s own clock' }],
  'win/desk.js': [{ fn: 'later', why: 'the layout queue (a frame\'s coalescing timer): not a message' }],
};

// each text write outside notice/ that is not a feedback message: a label, a data cell or a readout the page draws (the emergency cues
// already sit in a notice). Keyed by the function and the target expression (lhs): a write of another target in the same function is a finding.
const ALLOW_TEXT = {
  'bench/gauge.js': [
    { fn: 'range', lhs: 'hi.textContent', rhs: "num(hi_, 0)", why: 'the gauge\'s high end label: a numeric readout of the axis range' },
    { fn: 'range', lhs: 'lo.textContent', rhs: "num(lo_, 0)", why: 'the gauge\'s low end label: a numeric readout of the axis range' },
  ],
  'calibrate/history.js': [
    { fn: 'set', lhs: 'restore.textContent', rhs: "'Restore'", why: 'the Restore button\'s label (Restore / Confirm / back): a control label, its arming is the kit\'s arming()' },
    { fn: 'set', lhs: 'restore.textContent', rhs: "'Confirm'", why: 'the Restore button\'s label (Confirm while armed): a control label, not a message' },
    { fn: 'set', lhs: 'restore.textContent', rhs: "'Restore'", why: 'the Restore button\'s label (back to Restore after the confirm): a control label' },
  ],
  'calibrate/vision-paint.js': [
    { fn: 'paintLast', lhs: 'c.e.textContent', rhs: "r?.ok ? num(r.e_deg[c.i], 3) : '–'", why: 'the last row\'s e-deg cell: a data cell of the table' },
  ],
  'calibrate/vision.js': [
    { fn: 'update', lhs: 'put(calib)', rhs: "`Calibrate legs ${over.join(', ')}`", why: 'the Calibrate button\'s label (Calibrate legs …): a control label, the words name the legs' },
  ],
  'catch/balldash.js': [
    { fn: 'reset', lhs: 'c.textContent', rhs: "'–'", why: 'the ball dashboard\'s value cells reset to the dash: data cells' },
    { fn: 'reset', lhs: 'val.textContent', rhs: "'–'", why: 'the ball dashboard\'s tilt value reset to the dash: a data cell' },
    { fn: 'reset', lhs: 'gap.textContent', rhs: "mini.textContent = ''", why: 'the ball dashboard\'s gap cell reset to empty: a data cell' },
    { fn: 'reset', lhs: 'mini.textContent', rhs: "''", why: 'the ball dashboard\'s mini cell reset to empty: a data cell' },
    { fn: 'update', lhs: 'put(gap)', rhs: "!ball ? 'no ball on the plate' : ball.air == null ? `${num(ball.gap, 1)} mm above the plate` : ball.air ? `in the air: ${num(ball.gap, 1)} mm up` : 'on the plate'", why: 'the ball dashboard\'s gap readout: a data cell of the ball, not a message' },
    { fn: 'update', lhs: 'put(mini)', rhs: "ball ? `${num(Math.hypot(...ball.pos), 1)} mm off` : 'no ball'", why: 'the ball dashboard\'s mini readout: a data cell of the ball' },
  ],
  'catch/pitcher.js': [
    { fn: 'preview', lhs: 'put(outs.where)', rhs: "l ? (l.onPlate ? 'on the plate' : 'misses the plate') : 'never comes down'", why: 'the aim preview\'s landing output: a readout of the computed landing, a data cell' },
  ],
  'compare/window.js': [
    { fn: 'frame', lhs: 'put(delay)', rhs: "m.delay == null ? '–' : `${num(m.delay, 1)} ms`", why: 'the shadow delay readout (ms): a data cell of the comparison' },
    { fn: 'frame', lhs: 'put(btn)', rhs: "s && s.state !== 'off' ? 'shadow off' : 'shadow on'", why: 'the shadow toggle\'s label (shadow on / off): a control label' },
  ],
  'console/rate.js': [{ fn: 'frame', lhs: 'put(rateMax)', rhs: "rtMax == null ? '' : `max ${rateText(Math.min(kMax, rtMax))}`", why: 'the rate ceiling readout (max N×) beside the TIME slider: a data cell' }],
  'disturb/card.js': [
    { fn: 'render', lhs: 'put(capNote)', rhs: "`${r.label} ${edits[r.key]} ${r.unit} at ${pct} %`", why: 'the weight\'s cap readout (edits and the unit): a data readout of the card' },
    { fn: 'changed', lhs: 'put(where)', rhs: "k.on === 'torque' ? `about ${k.axis}` : k.on === 'base' ? `the table, along ${vec(dir, 2)}` : `at ${vec(at)} mm${dir ? `, along ${vec(dir, 2)}` : ''}`", why: 'the drag\'s where readout (about the axis, along the vector): a data readout' },
    { fn: 'frame', lhs: 'put(mini)', rhs: "live ? `${live} acting` : d.weight ? `${d.weight.mass} kg on` : ''", why: 'the disturb card\'s mini readout (acting, the weight on): a state word of the card' },
  ],
  'disturb/gweight.js': [
    { fn: 'pm', lhs: 'put(kgText)', rhs: "`${session.kept} kg`", why: 'the weight ghost\'s kg readout (after a wheel step): a data readout of the drag' },
    { fn: 'show', lhs: 'ghost.children[0].textContent', rhs: "'⚖'", why: 'the weight ghost\'s glyph: a fixed symbol of the drag' },
    { fn: 'show', lhs: 'ghost.children[1].textContent', rhs: "`${drag.kg} kg`", why: 'the weight ghost\'s kg readout: a data readout of the drag' },
    { fn: 'attachWeight', lhs: 'put(kgText)', rhs: "`${session.kept} kg`", why: 'the weight ghost\'s kg readout (on attach): a data readout of the drag' },
  ],
  'disturb/guia.js': [
    { fn: 'sync', lhs: 'dirBtn@aria-label', rhs: '`${dir}: click direction`', why: "the direction button's accessible name (its direction, click direction): a control label, not a message" },
    { fn: 'sync', lhs: 'twistBtn@aria-label', rhs: '`${twist}: sign`', why: "the twist button's accessible name (its sign): a control label, not a message" },
  ],
  'disturb/pins.js': [{ fn: 'frame', lhs: 'c.el.textContent', rhs: "text", why: 'a pin\'s value cell: a data cell of the host frame' }],
  'lease.js': [{ fn: 'paint', lhs: 'take.textContent', rhs: "confirming ? 'Confirm take' : 'Take control'", why: 'the take control button\'s label (Take control / Confirm take): a control label' }],
  'library.js': [{ fn: 'update', lhs: 'r.name.textContent', rhs: "it.title", why: 'a window\'s name in the Components menu: data (the window\'s title)' }],
  // the loader draws before the page's code (it imports the kit's plumbing only, never notice/ or ui.js): its own lines, by design. Its
  // polite status is declared in web/control.html (the markup's role="status"), not written here
  'loader.js': [
    { fn: 'render', lhs: 'line.textContent', rhs: "v.error ? `${v.error.label} failed: ${v.error.message}` : v.stalled ? `${c.label}: no progress for ${Math.round(v.stalled / 1000)} s · ${c.detail}` : c ? `${c.label}${c.detail ? ` · ${c.detail}` : ''}` : ''", why: 'the loader\'s current-step line (before the page code): it draws before notice/ exists' },
    { fn: 'render', lhs: 'r.detail.textContent', rhs: "s.detail", why: 'a stage\'s detail (before the page code): the loader draws before notice/ exists' },
    { fn: 'render', lhs: 'r.time.textContent', rhs: "s.ms === null ? '' : `${num(s.ms / 1000, 2)} s`", why: 'a stage\'s time (before the page code): the loader draws before notice/ exists' },
  ],
  'machinepill.js': [
    { fn: 'hello', lhs: 'put(sub)', rhs: "kind === 'sim' ? 'simulated machine' : kind === 'emu' ? 'emulated G474 firmware' : m.machineInfo?.device ?? 'real machine'", why: 'the machine pill\'s sub line (the device name): a readout of the link, not a message' },
    { fn: 'frame', lhs: 'put(lwhere)', rhs: "v.where || (h?.kind === 'emu' ? 'the emulator, in this process' : '–')", why: 'the link\'s where word (the emulator, this process): a state word of the link' },
  ],
  'panels/camera.js': [
    { fn: 'update', lhs: 'put(age)', rhs: "c ? `· ${num(1e3 * (host.t - c.t), 0)} ms` : ''", why: 'the frame age readout (ms): a data readout of the camera' },
    { fn: 'update', lhs: 'put(mini)', rhs: "c === undefined ? 'live' : !c ? 'no frame' : c.px ? `ball · ${num(1e3 * (host.t - c.t), 0)} ms` : 'not seen'", why: 'the camera card\'s mini readout (live, no frame, not seen): a state word of the card' },
  ],
  'panels/drives.js': [
    { fn: 'configure', lhs: 'omega.lastChild.textContent', rhs: "`ω of ${rpmMax}`", why: 'the omega axis label (ω of rpm): a data label' },
    { fn: 'update', lhs: 'put(mini)', rhs: "`${num(dist, 2)} mm ${num(distDeg, 1)}°`", why: 'the drives card\'s mini readout (the peak load per leg): a data readout' },
  ],
  'panels/now.js': [{ fn: 'update', lhs: 'put(dist)', rhs: "s.dist == null ? '–' : `${num(s.dist, 2)} mm ${num(s.deg, 1)}°`", why: 'the Now panel\'s distance readout (mm and degrees to target): a data readout' }],
  'panels/timeline.js': [
    { fn: 'labels', lhs: 'c.name.lastChild.textContent', rhs: "view === 'pose' ? AXES[k] : `L${k}`", why: 'a timeline row\'s label: a data label' },
    { fn: 'update', lhs: 'put(mini)', rhs: "lag == null ? '' : `lag ${num(lag, 3)} mm`", why: 'the timeline\'s mini readout (the lag in mm): a data readout' },
  ],
  'pause.js': [{ fn: 'paint', lhs: 'pauseBtn@aria-label', rhs: 'v.title', why: "the pause button's accessible name (the pause control's own title word): a control label, not a message" }, { fn: 'paint', lhs: 'lbl.textContent', rhs: "v.label", why: 'the pause button\'s label: a control label' }],
  'pick.js': [
    { fn: 'open', lhs: 'name.textContent', rhs: "full", why: 'a pick row\'s name: data (the entry\'s name)' },
    { fn: 'open', lhs: 'meta.textContent', rhs: "`id ${id} · ${num(entry.volume / 1000, 2)} cm³`", why: 'a pick row\'s id and volume: data' },
    { fn: 'sync', lhs: 'isolate.textContent', rhs: "shown() === picked.mesh.userData.name ? 'Show all' : 'Isolate'", why: 'the isolate button\'s label (Isolate / Show all): a control label' },
  ],
  'pose.js': [{ fn: 'readout', lhs: 'put(mini)', rhs: "off ? `${off} ax${off > 1 ? 'es' : 'is'} off home` : 'home'", why: 'the Pose control\'s mini readout (the offset from home): a state word of the card' }],
  'power.js': [
    { fn: 'busyOr', lhs: 'node.textContent', rhs: "label", why: 'a control\'s label after its busy end (the word the control keeps): a control label; busyAnnounce is the announcer' },
    { fn: 'paint', lhs: 'landing.btn.textContent', rhs: "live('land') ? 'Yes: it stands as drawn' : 'Confirm landing'", why: 'the landing confirm button\'s label: a control label' },
  ],
  'power/reboot.js': [
    { fn: 'paint', lhs: 'b.textContent', rhs: "`Reboot L${i}`", why: 'a reboot button\'s label: a control label; its busy is busyAnnounce' },
  ],
  'viewcube.js': [{ fn: 'viewCube', lhs: 'text.textContent', rhs: "a", why: 'a view cube face\'s label: a fixed label' }],
  'win/desk.js': [{ fn: 'setSize', lhs: 'w.grow@aria-label', rhs: "big ? 'smaller' : 'larger'", why: "the grow button's accessible name (smaller / larger): a control label of its window, not a message" }, { fn: 'setSize', lhs: 'w.grow.textContent', rhs: "big ? '⤡' : '⤢'", why: 'a window\'s grow glyph (⤡ / ⤢): a fixed symbol of its button' }],
};

// a deferred callback that writes a message-shaped text, recorded by the function that schedules it. Only the loader's own frame: its progress
// line draws before notice/ exists (the loader imports the kit's plumbing only); any other deferred write is a finding.
const ALLOW_DEFERRED = {
  'loader.js': [{ fn: 'draw', why: "the loader's own paint frame (requestAnimationFrame(render)): redraws the start-up progress line, which draws before notice/ exists" }],
};

// the kit's surface: a module that re-exports the kit whole (`export * from` the kit's ui) is the page's door to the kit, and every page module
// that takes a feedback builder from it is a finding by name (rule 2). Recorded, with its reason, so the exception is visible.
const KIT_SURFACE = {
  'ui.js': 'the page\'s kit surface: re-exports hwc/ui whole; the feedback builders reach a page module only through notice/ (rule 2)',
};

function files(dir, out = []) {
  for (const name of readdirSync(dir)) {
    const p = join(dir, name);
    if (statSync(p).isDirectory()) files(p, out);
    else if (name.endsWith('.js')) out.push(p);
  }
  return out;
}

const count = (xs) => xs.reduce((m, x) => m.set(x, (m.get(x) ?? 0) + 1), new Map());
const textKey = (fn, lhs, rhs) => `${fn} ${lhs} = ${rhs}`;
// a pin's rhs is compared as its normalized token stream (the walker's form), so a reformatted pin is the same record
const pinRhs = (rhs) => canonOf(rhs);

// the findings of one module: the hits that are never allowed, its timer sites against its record (the same multiset of functions), and its
// text writes against their record (the same multiset of function and target)
export function siteFindings(rel, hits, allowed = [], allowedText = [], allowedKit = null, allowedDeferred = []) {
  const out = [];
  // notice/ is the feedback forms: its own timers and text are its job, so only a live-region write is judged there, and role.js is the one writer
  if (rel.startsWith('notice/')) return rel === 'notice/role.js' ? [] : hits.filter((h) => h.kind === 'role' || h.kind === 'aria-live').map((h) => `${rel}:${h.line} [${h.kind}] ${h.what}`);
  const kit = allowedKit ?? KIT_SURFACE[rel];
  for (const h of hits) {
    if (h.kind === 'timer' || h.kind === 'text-write' || h.kind === 'timer-writes') continue;
    if (kit && h.kind === 'kit-feedback' && h.what.startsWith('export * from')) continue; // the recorded kit surface (KIT_SURFACE)
    out.push(`${rel}:${h.line} [${h.kind}] ${h.what}`);
  }
  const sites = hits.filter((h) => h.kind === 'timer' || h.kind === 'timer-writes');
  for (const h of sites) if (h.kind === 'timer-writes' && !allowedDeferred.some((a) => a.fn === h.fn)) out.push(`${rel}:${h.line} [timer-writes] ${h.what} (in ${h.fn})`);
  const got = count(sites.filter((h) => h.kind === 'timer').map((h) => h.fn));
  const want = count(allowed.map((a) => a.fn));
  for (const fn of new Set([...got.keys(), ...want.keys()])) {
    const g = got.get(fn) ?? 0, w = want.get(fn) ?? 0;
    if (g > w) out.push(`${rel} [timer] ${g - w} timer(s) in ${fn} not recorded in ALLOW_TIMERS (a message's timer is notice's; a new timer needs its purpose)`);
    if (g < w) out.push(`${rel} [timer] ALLOW_TIMERS records ${w - g} timer(s) in ${fn} that are gone: remove the entry`);
  }
  const texts = hits.filter((h) => h.kind === 'text-write');
  const gotT = count(texts.map((h) => textKey(h.fn, h.lhs, h.rhs)));
  const wantT = count(allowedText.map((a) => textKey(a.fn, a.lhs, pinRhs(a.rhs))));
  for (const k of new Set([...gotT.keys(), ...wantT.keys()])) {
    const g = gotT.get(k) ?? 0, w = wantT.get(k) ?? 0;
    if (g > w) out.push(`${rel} [text] ${g - w} text write(s) "${k}" not recorded in ALLOW_TEXT (a feedback message is a notice form; a label or a data cell records its reason)`);
    if (g < w) out.push(`${rel} [text] ALLOW_TEXT records ${w - g} write(s) "${k}" that are gone: remove the entry`);
  }
  return out;
}

function findings() {
  const out = [];
  for (const f of files(CONTROL)) {
    const rel = relative(CONTROL, f);
    out.push(...siteFindings(rel, hitsOf(readFileSync(f, 'utf8')), ALLOW_TIMERS[rel] ?? [], ALLOW_TEXT[rel] ?? [], undefined, ALLOW_DEFERRED[rel] ?? []));
  }
  return out;
}

test('the page modules put a message in a live region only through notice/ (roles, aria-live, kit builders, text writes, message timers)', () => {
  assert.deepEqual(findings(), [], 'a feedback hit outside notice/: route it through inlineNote, progress, notice, stateWord, liveNode or reasonLine');
});

test('the ratchet: each timer and text-write record has a purpose of 30+ characters; no record is stale; no site is unrecorded', () => {
  for (const [rel, list] of Object.entries({ ...ALLOW_TIMERS, ...ALLOW_TEXT })) for (const { why } of list) assert.ok(why.length >= 30, `${rel}: a purpose of 30+ characters (${why})`);
  const stale = findings().filter((s) => s.includes('records') || s.includes('not recorded'));
  assert.deepEqual(stale, [], 'the timer and text sites match the record');
});

// each must-fail fixture: a page-module snippet the guard must flag (`kind` among its hits; and a finding from siteFindings, with the record
// the fixture names when it has one). Every probe that defeated the earlier guard is here: a probe that passes is a hole.
const MUST_FAIL = [
  ['M1 a ternary whose branch is live', "el('p', { role: c ? 'alert' : 'group' });", 'role'],
  ['M2 a role from a variable', 'n.role = r;', 'role'],
  ['M3 setAttribute with a variable name', "n.setAttribute(v, 'polite');", 'role'],
  ['M4 innerHTML with a live role literal', "n.innerHTML = '<p role=\"alert\">x</p>';", 'role'],
  ['M5 a namespace import of the kit\'s note', "import * as k from '../ui.js'; k.note(1);", 'kit-feedback'],
  ['M6 an ariaLive assignment', "n.ariaLive = 'polite';", 'aria-live'],
  ['F2 N03 destructuring target: [n.textContent] = [x]', "function f(n){ [n.textContent] = ['saved']; }", 'text-write'],
  ['F2 N10 append of a spread literal array of a value', "function f(n, m){ n.append(...[m]); }", 'text-write'],
  ['F2 N13 kit el() option textContent with words', "import { el } from './ui.js'; function f(m){ return el('span', { textContent: m }); }", 'text-write'],
  ['F2 N14 innerHTML literal words with no role', "function f(n){ n.innerHTML = 'Refused: the link is down'; }", 'text-write'],
  ['F2 N06 a setTimeout alias called later (raw timer name, outside policy.js)', "function f(n){ const later = setTimeout; later(() => { n.hidden = false; }, 2000); }", 'timer'],
  ['M7 a timer that only hides a node', "setTimeout(() => { node.hidden = true; }, 3000);", 'timer-writes'],
  ['M8 a computed-literal textContent write', "n['textContent'] = 'saved';", 'text-write'],
  ['M9 a variable-key textContent write', "const k = 'textContent'; n[k] = 'saved';", 'text-write'],
  ['M10 a computed key that carries a live role', "el('p', { [K]: 'alert' });", 'role'],
  ['M11 Object.assign with textContent', "Object.assign(n, { textContent: 'saved' });", 'text-write'],
  ['M12 insertAdjacentHTML with variable markup', "const h = '<p role=\"alert\">x</p>'; n.insertAdjacentHTML('beforeend', h);", 'role'],
  ['M13 setAttributeNS with role', "n.setAttributeNS(null, 'role', 'alert');", 'role'],
  ['M13b setAttribute role with computed value', "n.setAttribute('role', levelRole(lvl));", 'role'],
  ['M13c attributes write aria-live', "n.attributes.setNamedItem(x);\nn.attributes['aria-live'] = 'polite';", 'role'],
  ['M14 Element.prototype.setAttribute.call', "Element.prototype.setAttribute.call(n, 'role', 'alert');", 'role'],
  ['M15 replaceChildren with a message', "n.replaceChildren('saved');", 'text-write'],
  ['M16 append with a message', "n.append('saved');", 'text-write'],
  ['M17 Object.defineProperty role', "Object.defineProperty(n, 'role', { value: 'alert' });", 'role'],
  ['M18 a kit builder from a re-export module', "import { progressRow } from './kitx.js'; progressRow({});", 'kit-feedback'],
  ['M18b a re-export of the kit builder', "export { note } from '../ui.js';", 'kit-feedback'],
  ['M18c export * from the kit', "export * from 'hwc/ui/index.js';", 'kit-feedback'],
  ['M19 a queueMicrotask that repurposes a node', 'queueMicrotask(() => { n.hidden = false; });', 'timer-writes'],
  ['M20 a timer that writes through a bare put()', "function f(){ setTimeout(() => put(n, 'saved'), 2000); }", 'timer-writes'],
  ['bare put() in a recorded timer', "function adopt(){ setTimeout(() => put(n, 'saved'), 2000); }", 'timer-writes'],
  ['bare refuse-like call in a recorded timer', "function adopt(){ setTimeout(() => showRefusal(n, 'not sent'), 2000); }", 'timer-writes'],
  ['hidden flag in a recorded timer', 'function adopt(){ setTimeout(() => { n.root.hidden = false; }, 2000); }', 'timer-writes'],
  ['a put() of words', "put(n, 'refused: out of reach');", 'text-write'],
  ['a put() of a conditional words value', "put(n, busy ? 'measuring…' : 'board: not measured yet');", 'text-write'],
  // round 3 (the bypass probes P01–P20 that are plausible accidental sinks; the deliberate evasions are OUT_OF_SCOPE in the walker)
  ['P01 a computed key built by concatenation', "const a = 'text'; n[a + 'Content'] = 'saved';", 'text-write'],
  ['P04 innerHTML template with a live role', 'n.innerHTML = `<p role="alert">${m}</p>`;', 'role'],
  ['P05 createContextualFragment (markup may carry a role)', "const f = r.createContextualFragment('<p role=\"alert\">x</p>'); n.append(f);", 'role'],
  ['P06 insertNode of a text node', "r.insertNode(document.createTextNode('saved'));", 'text-write'],
  ['P07 insertAdjacentText', "n.insertAdjacentText('beforeend', 'saved');", 'text-write'],
  ['P10 setAttribute aria-label with a message', "n.setAttribute('aria-label', 'saved');", 'text-write'],
  ['P10b setAttribute title with a variable', 'n.setAttribute(\'title\', v);', 'text-write'],
  ['P11 firstChild.nodeValue', "n.firstChild.nodeValue = 'saved';", 'text-write'],
  ['P12 a Text node\'s .data', "t.data = 'saved';", 'text-write'],
  ['P13 appendChild of a text node', "n.appendChild(document.createTextNode('saved'));", 'text-write'],
  ['P15 setAttributeNode (an attribute node the walker does not read)', "const a = document.createAttribute('role'); a.value = 'alert'; n.setAttributeNode(a);", 'role'],
  ['P19 replaceChildren of a text node', "n.replaceChildren(document.createTextNode('saved'));", 'text-write'],
  ['P20 replaceChildren of String(msg), behind a then', "Promise.resolve().then(() => n.replaceChildren(String(msg)));", 'text-write'],
  ['P17 a timer whose callback calls an imported helper', "import { render } from './x.js'; function adopt(){ setTimeout(() => render(n), 2000); }", 'timer-writes'],
  ['P18 a timer whose callback calls a local helper that writes (one level)', "function flip(n){ n.textContent = 'saved'; } function adopt(){ setTimeout(() => flip(n), 2000); }", 'timer-writes'],
];
// the same page-module shapes that are legal: each is no finding (the walker's kinds, timers aside)
const LOOKALIKES = [
  "el('div', { role: 'group' })", "el('div', { role: 'dialog', 'aria-label': 'commands' })", "el('svg', { role: 'img' })",
  "const role = 'status'; const note = 1;", "const r = n.role;", "n.setAttribute('data-x', 'alert');",
  "n.innerHTML = '<p class=\"alert\">x</p>';", "el('p', { 'aria-live': 'off' })", "import { inlineNote } from './notice/index.js'; inlineNote(1);",
  "import { busyAnnounce, button } from './ui.js';", "import * as ui from '../ui.js'; ui.button('x');",
  "setTimeout(() => { target.ready = true; }, 3000);",
  "g.style[side] = `${at}px`;", 'out[k] = v;', 'fields[key] = v;', '(links[i] ??= [])[k] = m;', "stateWord(n, 'x');", 'put(n, 3);',
  "put(n, num(x, 1));", 'const m = new Map(); m.set(k, v);',
];
const kinds = (src) => hitsOf(src).map((h) => h.kind);

test('the guard flags each must-fail fixture (every probe that defeated the earlier guard)', () => {
  for (const [name, src, kind] of MUST_FAIL) {
    assert.ok(kinds(src).includes(kind), `${name}: want [${kind}], got [${kinds(src).join(', ') || 'none'}]`);
    const found = siteFindings('fixture.js', hitsOf(src), [{ fn: 'adopt', why: 'a recorded timer, for the fixtures that name adopt as their site' }]);
    assert.ok(found.length > 0, `${name}: a finding (not a silent pass)`);
  }
});

test('M21: a label write swapped for a message write in the same recorded function fails (the target is part of the record)', () => {
  const src = "function paint(){ say.textContent = 'Refused: the link is down'; }";
  const found = siteFindings('power.js', hitsOf(src), [], [{ fn: 'paint', lhs: 'landing.btn.textContent', why: 'the landing confirm button label: a control label' }]);
  assert.ok(found.some((s) => s.includes('say.textContent')), 'the message write is not the recorded label');
  assert.ok(found.some((s) => s.includes('landing.btn.textContent') && s.includes('gone')), 'the recorded label is gone');
});

test('the guard passes each look-alike (no hit but timers)', () => {
  for (const src of LOOKALIKES) assert.deepEqual(kinds(src).filter((k) => k !== 'timer'), [], `look-alike flagged: ${src}`);
});

test('the ratchet: a timer whose callback writes a message is flagged even at its recorded site', () => {
  const hits = hitsOf("function restore() { setTimeout(() => { w.textContent = 'x'; }, 3000); }");
  const found = siteFindings('calibrate/x.js', hits, [{ fn: 'restore', why: 'a purpose long enough to pass the length check' }]);
  assert.ok(found.some((s) => s.includes('[timer-writes]')), 'the writing timer is a finding');
});

test('the ratchet: a second timer in a recorded function is not recorded and fails', () => {
  const hits = hitsOf('function poll() { setInterval(a, 1); setInterval(b, 2); }');
  const found = siteFindings('x.js', hits, [{ fn: 'poll', why: 'one recorded timer, not two in the same function' }]);
  assert.ok(found.some((s) => s.includes('not recorded')), 'the extra timer is a finding');
});

// Round 3 item 5: the loophole (a recorded label's write swapped for a message in the same function, same target) fails by its value;
// the walker's OUT_OF_SCOPE list is true (each listed evasion is not a hit: documented, not hidden); each caught probe is a finding.
test('the record pins the value: a recorded label swapped for a message in the same function and target fails (loophole)', () => {
  const labelOnly = "function set(revs) { restore.textContent = 'Restore'; restore.classList.remove('danger'); restore.textContent = 'Confirm'; restore.textContent = 'Restore'; }";
  const swapped = "function set(revs) { restore.textContent = 'Restore'; restore.textContent = r.message; restore.textContent = 'Restore'; }";
  const rec = [
    { fn: 'set', lhs: 'restore.textContent', rhs: "'Restore'", why: 'the Restore label (a control label: its state words)' },
    { fn: 'set', lhs: 'restore.textContent', rhs: "'Confirm'", why: 'the Restore label while armed (a control label, not a message)' },
    { fn: 'set', lhs: 'restore.textContent', rhs: "'Restore'", why: 'the Restore label after the confirm (a control label)' },
  ];
  assert.deepEqual(siteFindings('calibrate/history.js', hitsOf(labelOnly), [], rec), [], 'the recorded labels pass');
  const found = siteFindings('calibrate/history.js', hitsOf(swapped), [], rec);
  assert.ok(found.some((s) => s.includes('r.message')), 'the message written where a label was recorded is a finding (by its value)');
});

test('the deferred rule: a timer whose callback calls an imported helper is a finding; a local helper is resolved one level', () => {
  const imported = "import { render } from './x.js'; function adopt(){ setTimeout(() => render(n), 2000); }";
  assert.ok(siteFindings('f.js', hitsOf(imported), [{ fn: 'adopt', why: 'a recorded command timer for the fixture (30+ chars)' }]).some((s) => s.includes('[timer-writes]')));
  const quiet = "function read(n){ return n.dataset.x; } function adopt(){ setTimeout(() => read(n), 2000); }";
  assert.deepEqual(siteFindings('f.js', hitsOf(quiet), [{ fn: 'adopt', why: 'a recorded command timer for the fixture (30+ chars)' }]), [], 'a local helper that writes no message is no finding');
});

// the deliberate evasions (the walker's OUT_OF_SCOPE): each is not a hit, by design (documented so the boundary is visible)
test('OUT_OF_SCOPE evasions are not hits (the list is true), and every caught probe is a finding', async () => {
  const { OUT_OF_SCOPE } = await import('./control_notice_walk.mjs');
  assert.ok(OUT_OF_SCOPE.length >= 6, 'the list names the evasions the walker does not see');
  for (const { src, why } of OUT_OF_SCOPE) {
    assert.ok(why.length >= 30, `a reason for: ${src}`);
    const hits = hitsOf(src).filter((h) => h.kind !== 'timer');
    assert.deepEqual(hits.map((h) => h.kind), [], `an out-of-scope evasion is not a hit: ${src}`);
  }
});

// the record is the value's normalized token stream: quote style, spacing, and comments in a pin or a site do not change it; a changed word does
test('a reformatted record matches: quote style, ?: spacing and comments are not a difference; a changed word is', () => {
  const src = "function set(ok){ restore.textContent = ok ? 'Restore' : 'Back'; }";
  const same = [{ fn: 'set', lhs: 'restore.textContent', rhs: '  ok  ?  "Restore"  :  \'Back\' /* the label */', why: 'the restore label (ok or back): a control label' }];
  assert.deepEqual(siteFindings('x.js', hitsOf(src), [], same), [], 'the reformatted pin is the same record');
  const changed = [{ fn: 'set', lhs: 'restore.textContent', rhs: 'ok ? "Restore" : "Undo"', why: 'the restore label (ok or back): a control label' }];
  assert.ok(siteFindings('x.js', hitsOf(src), [], changed).some((s) => s.includes('not recorded')), 'a changed word is a finding');
});

// a reason names its constant the way the code spells it: a policy key (policy.<group>.<key>) must exist in policy.js, and a *_MS constant
// must be declared in web/control (a name that matches nothing is a stale reason, which the ratchet must not let stand)
test('every timer reason names a policy key or a constant that exists (a reason that names nothing real fails)', () => {
  const jsFilesIn = (d) => readdirSync(d).flatMap((f) => { const q = join(d, f); return statSync(q).isDirectory() ? jsFilesIn(q) : q.endsWith('.js') ? [q] : []; });
  const declared = (name) => jsFilesIn(CONTROL).some((f) => /\b(const|let) NAME\b/.test(readFileSync(f, 'utf8').replace('NAME', name)) || readFileSync(f, 'utf8').includes(`const ${name} `));
  const bad = [];
  for (const [file, records] of Object.entries(ALLOW_TIMERS)) {
    for (const r of records) {
      for (const m of r.why.matchAll(/policy\.([a-z]+)\.([a-zA-Z]+)/g)) {
        if (!(policy[m[1]] && Object.hasOwn(policy[m[1]], m[2]))) bad.push(`${file} ${r.fn}: policy.${m[1]}.${m[2]} is not a key of policy.js`);
      }
      for (const m of r.why.matchAll(/\(([A-Z][A-Z_]*_MS)\)/g)) {
        if (!declared(m[1])) bad.push(`${file} ${r.fn}: ${m[1]} is not declared in web/control`);
      }
    }
  }
  assert.deepEqual(bad, []);
});
