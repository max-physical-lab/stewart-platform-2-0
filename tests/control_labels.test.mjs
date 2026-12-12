// The page's words (Phase 6): one verb, one label; one label, one verb (the tagged buttons, control_tags.mjs labelsOf); and the
// three meanings of "Move" use three words: Drag (the TOOL that drags the plate), Move (the MODE), Disturb (the TOOL of the hands).
// No page string calls the drag tool Move, the hands Hand, or the Move mode's reasons by the tool's name. In the node suite (CI).
import assert from 'node:assert/strict';
import { readFileSync, readdirSync, statSync } from 'node:fs';
import { join, relative } from 'node:path';
import test from 'node:test';
import { labelsOf } from './control_tags.mjs';

const ROOT = new URL('../web/control/', import.meta.url).pathname;
const files = (d) => readdirSync(d).flatMap((n) => (statSync(join(d, n)).isDirectory() ? files(join(d, n)) : n.endsWith('.js') ? [join(d, n)] : []));
const sources = files(ROOT).map((f) => ({ file: relative(ROOT, f), text: readFileSync(f, 'utf8') }));
const read = (name) => readFileSync(join(ROOT, name), 'utf8');
const rows = sources.flatMap(({ file, text }) => labelsOf(text, file));

// the allow-lists: a case that is right by design, with its reason; an entry whose case is gone fails the test below
const VERB_LABELS_OK = {
  'calrun.trim': 'the legs card\'s trim: − (down) and + (up) are the two directions of one verb, two buttons',
};
const LABEL_VERBS_OK = {
  Reload: 'the Legs card\'s status re-read (cal.status) and the History card\'s re-read (cal.history): each under its card\'s title',
};

// the tags with no literal label: their node is a variable a caller or a kit builds (its words are that builder's), by file and verb
const NULL_OK = {
  'calibrate/job.js calrun.fit': 'the four fit buttons (lens, selfcal, baseline, geom): tag(b, …) on the button b the caller built',
  'calibrate/vision.js cal.vision.live': 'the Vision switch: tag(sw.root, …), its words are the kit switch\'s',
  'calibrate/vision.js calrun.vision.follow': 'the Follow switch: tag(follow.root, …), its words are the kit switch\'s',
  'catch/pitcher.js sim.kind': 'the kind selector: tag(kind.root, …), its options are the kit segs\'',
  'catch/pad.js sim.preview': 'the aim pad: an svg (aria-label \'aim the throw\'), not a button',
  'console/rate.js sim.timescale': 'the TIME slider: tag(sl.range, …), its name is the kit slider\'s label',
  'disturb/guia.js sim.disturb': 'the action row: tag(el(…, grid.root), …), each tile\'s word is ACTIONS (see the Disturb test below)',
  'disturb/guia.js sim.stream': 'the action grid: tag(grid.root, …), each tile\'s word is ACTIONS (see the Disturb test below)',
  'modeswitch.js mode': 'the mode segs: tag(s ? s.root : …, …), the mode names are the host\'s (modereg.py)',
  'panels/fan.js fan.set': 'the fan and lamp switches: tags.set(sw.root), its word is the kit toggle\'s (Fan, Lamp)',
  'panels/fan.js fan.get': 'the fan Read button: tags.get(button(…)) in outputRow, its word is that row\'s',
  'panels/fan.js light.set': 'the lamp switch: tags.set(sw.root), its word is the kit toggle\'s (Lamp)',
  'panels/fan.js light.get': 'the lamp Read button: tags.get(button(…)) in outputRow, its word is that row\'s',
  'pause.js sim.pause': 'the Pause button: tag(pauseT.root, …), its word is the pause kit\'s',
  'power.js power.reboot': 'the reboot cells: tag(el(…), …), its words are the cells\' own',
};
// a floor: the labelled tags the page has (a scanner that reads fewer than these has lost its reach, and the test would pass empty)
const LABELLED_FLOOR = 28;

const labelsByVerb = new Map(), verbsByLabel = new Map();
const add = (m, k, v) => (m.get(k) ?? m.set(k, new Set()).get(k)).add(v);
for (const r of rows) {
  if (r.label == null) continue;
  add(labelsByVerb, r.verb, r.label);
  add(verbsByLabel, r.label, r.verb);
}

test('a verb has one label on the page (VERB_LABELS_OK: the reasons)', () => {
  const bad = [...labelsByVerb].filter(([v, s]) => s.size > 1 && !VERB_LABELS_OK[v]).map(([v, s]) => `${v}: ${[...s].join(' | ')}`);
  assert.deepEqual(bad, []);
});

test('a label names one verb on the page (LABEL_VERBS_OK: the reasons)', () => {
  const bad = [...verbsByLabel].filter(([l, s]) => s.size > 1 && !LABEL_VERBS_OK[l]).map(([l, s]) => `${l}: ${[...s].join(', ')}`);
  assert.deepEqual(bad, []);
});

test('every tag has a label, or is a variable node NULL_OK names; the labelled count meets the floor', () => {
  const unlabelled = rows.filter((r) => r.label == null).map((r) => `${r.file} ${r.verb}`);
  const unnamed = unlabelled.filter((k) => !NULL_OK[k]);
  assert.deepEqual(unnamed, [], 'a tag with no literal label: add its literal, or name its variable node in NULL_OK');
  const stale = Object.keys(NULL_OK).filter((k) => !unlabelled.includes(k));
  assert.deepEqual(stale, [], 'a NULL_OK entry whose tag is gone or now labelled');
  const labelled = rows.filter((r) => r.label != null).length;
  assert.ok(labelled >= LABELLED_FLOOR, `${labelled} labelled tags, at least ${LABELLED_FLOOR}`);
});

test('an allow-list entry is for a case that still exists', () => {
  for (const v of Object.keys(VERB_LABELS_OK)) assert.ok((labelsByVerb.get(v)?.size ?? 0) > 1, `${v} has two labels`);
  for (const l of Object.keys(LABEL_VERBS_OK)) assert.ok((verbsByLabel.get(l)?.size ?? 0) > 1, `${l} names two verbs`);
});

// the three meanings: Drag (the tool that drags the plate), Move (the mode), Disturb (the hands); each word has one meaning
test('the three meanings of Move: the drag tool is Drag, the hands are Disturb, the mode stays Move', () => {
  const console = read('console.js');
  assert.match(console, /tool\('move', 'Drag'\)/, 'the TOOL row: Drag');
  assert.match(console, /tool\('hand', 'Disturb'\)/, 'the TOOL row: Disturb');
  assert.match(readFileSync(new URL('../host/contract/modereg.py', import.meta.url), 'utf8'), /ModeSpec\("Move"/, 'the mode is Move (host/contract/modereg.py)');
});

// the words the three meanings must not borrow: the tool is not "Move pose", "Move tool" or "Move is not available"; the hands are not "Hand"
test('no page string calls the drag tool Move or the hands Hand', () => {
  const bad = sources.flatMap(({ file, text }) => [...text.split('\n').filter((l) => !/^\s*\/\//.test(l)).join('\n').matchAll(/(['"`])([^'"`\n]*\b(?:Move pose|Move tool|Move is not available|Move edits|Hand)\b[^'"`\n]*)\1/g)]
    .map((m) => `${file}: ${m[2]}`));
  assert.deepEqual(bad, []);
});

// the Disturb dock's three actions (gmodel.js ACTIONS, on a grid whose label is a variable) read as the host's kinds do (kinds.py KINDS)
test('the Disturb dock offers Drag, Rotate and Hit, as the host\'s kinds are', () => {
  assert.match(read('disturb/gmodel.js'), /ACTIONS = \[\['drag', 'Drag'\], \['rotate', 'Rotate'\], \['hit', 'Hit'\]\]/, 'the tiles (ACTIONS)');
  assert.match(readFileSync(new URL('../host/world/kinds.py', import.meta.url), 'utf8'), /KINDS = \("drag", "rotate", "hit"\)/, 'the host kinds (kinds.py KINDS)');
});
