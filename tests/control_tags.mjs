// The page's data-verb tags, read from the sources: ui.js's tag(node, 'type.action', 'widget') calls (the last two arguments, found by
// scanning the call's parentheses, so a nested call's arguments are not taken) and 'data-verb': …, 'data-widget': … pairs in an el()
// call. A template literal's ${…} reads as a digit (norm). A widget's placeholders read as its row's arguments (pattern): <name> is the
// row's argument `name`, its enum's values or its integer bounds, from tests/fixtures/verbs.json (the table, generated); ± is a sign.
// A tag the scanner cannot read is verb '?' (unreadable), never skipped, except a file DYNAMIC names with its reason.
// No tests here: the importers (control_verbs.test.mjs, control_calibrate.test.mjs) run them.
import { readFileSync, readdirSync, statSync } from 'node:fs';
import { join } from 'node:path';

const CALL = /(?<!function )\btag\(/g;
const PAIR = /'data-verb': '(\w+(?:\.\w+)*)', 'data-widget': '([^']*)'/g;
const VERB_KEY = /['"]data-verb['"]\s*:/g;
const LIT = /^(?:'([^']*)'|`([^`]*)`)$/;
const PH_SPLIT = /(<\w+>|±)/;
// the files whose data-verb is not a literal (file → why): the ⌘K palette lists hello.verbs' rows, so its tag is the row, not a control
export const DYNAMIC = { 'palette.js': 'lists the verb table rows (verbKey(v)); its items are not controls' };

const esc = (s) => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
export const norm = (w) => w.replace(/\$\{[^}]*\}/g, '0');
export const isPattern = (w) => /<\w+>|±/.test(w);
export const where = (t) => `${t.file}:${t.line}`;
export const unreadable = (t) => `${where(t)}: data-verb is not a literal the scanner reads (fix the call, or exempt the file in DYNAMIC)`;

// the regex of one placeholder, from the row's argument of that name (args: name → {type, choices?, lo?, hi?}, the fixture's)
function placeholder(name, row) {
  const a = row?.args?.[name];
  if (a?.choices) return `(?:${a.choices.map(esc).join('|')})`;
  if (Number.isInteger(a?.lo) && Number.isInteger(a?.hi) && a.hi - a.lo < 100) {
    const xs = [];
    for (let i = a.lo; i <= a.hi; i++) xs.push(String(i));
    return `(?:${xs.join('|')})`;
  }
  throw new Error(`placeholder <${name}>: row ${row?.verb ?? '?'} has no enum or integer bounds for it`);
}

// the anchored regex of a widget: <name> its row's argument (throws when the row has none to read), ± a sign
export const pattern = (w, row) => new RegExp('^' + w.split(PH_SPLIT).map((p) => (p === '±' ? '[+-]' : /^<\w+>$/.test(p)
  ? placeholder(p.slice(1, -1), row) : esc(p))).join('') + '$');

// 1 where text is a comment (// or /* */), 0 elsewhere: a comment's words (a `tag(` in prose) are no call, no tag
function commentMask(text) {
  const mask = new Uint8Array(text.length);
  for (let i = 0; i < text.length; i++) {
    const c = text[i];
    if (c === '/' && text[i + 1] === '/') {
      const e = text.indexOf('\n', i), end = e < 0 ? text.length : e;
      mask.fill(1, i, end);
      i = end;
    } else if (c === '/' && text[i + 1] === '*') {
      const e = text.indexOf('*/', i + 2), end = e < 0 ? text.length : e + 2;
      mask.fill(1, i, end);
      i = end - 1;
    } else if (c === "'" || c === '"' || c === '`') {
      let j = i + 1;
      while (j < text.length && text[j] !== c && !(text[j] === '\n' && c !== '`')) j += text[j] === '\\' ? 2 : 1;
      i = j;
    }
  }
  return mask;
}

// the index just past the string literal that opens at text[i]; null when a ' or " string meets a newline first (a regex literal
// such as /'/g, or a broken string), or the text ends first
function skipString(text, i) {
  const q = text[i];
  for (let j = i + 1; j < text.length; j++) {
    if (text[j] === '\\') j++;
    else if (text[j] === '\n' && q !== '`') return null;
    else if (text[j] === q) return j + 1;
  }
  return null;
}

// the top-level arguments of the call whose argument list starts at text[i] (comments, strings and brackets respected); null: unreadable
function callArgs(text, i) {
  const out = [];
  let depth = 0, cur = '';
  for (; i < text.length; i++) {
    const c = text[i];
    if (c === '/' && text[i + 1] === '/') { const e = text.indexOf('\n', i); i = e < 0 ? text.length : e; continue; }
    if (c === '/' && text[i + 1] === '*') { const e = text.indexOf('*/', i + 2); i = e < 0 ? text.length : e + 1; continue; }
    if (c === "'" || c === '"' || c === '`') {
      const e = skipString(text, i);
      if (e === null) return null;
      cur += text.slice(i, e);
      i = e - 1;
      continue;
    }
    if ('([{'.includes(c)) depth++;
    else if (')]}'.includes(c)) {
      if (depth === 0) return [...out, cur.trim()].filter(Boolean);
      depth--;
    } else if (c === ',' && depth === 0) { out.push(cur.trim()); cur = ''; continue; }
    cur += c;
  }
  return null;
}

// [{verb, widget, file, line}] of one source text (file: its name, for the messages)
export function tagsOf(text, file) {
  const out = [];
  const at = (i) => text.slice(0, i).split('\n').length;
  const mask = commentMask(text);
  for (const c of text.matchAll(CALL)) {
    if (mask[c.index]) continue;
    const [verb, widget] = (callArgs(text, c.index + c[0].length) ?? []).slice(-2);
    const v = LIT.exec(verb ?? ''), w = LIT.exec(widget ?? '');
    const line = at(c.index);
    out.push(v && w ? { verb: v[1] ?? v[2], widget: norm(w[1] ?? w[2]), file, line } : { verb: '?', widget: widget ?? '', file, line });
  }
  const literal = new Set();
  for (const m of text.matchAll(PAIR)) {
    if (mask[m.index]) continue;
    literal.add(m.index);
    out.push({ verb: m[1], widget: m[2], file, line: at(m.index) });
  }
  // a data-verb that is no literal pair: its value is the non-literal (exempt in DYNAMIC), or a hand-typed literal (never exempt)
  for (const m of text.matchAll(VERB_KEY)) {
    if (mask[m.index]) continue;
    const quoted = /^\s*['"`]/.test(text.slice(m.index + m[0].length));
    if (!literal.has(m.index) && (quoted || !(file in DYNAMIC))) out.push({ verb: '?', widget: '', file, line: at(m.index) });
  }
  return out;
}

// the .js files under dir: [{path, file}] (file: relative to dir)
function jsFiles(dir) {
  const walk = (d) => readdirSync(d).flatMap((n) => (statSync(join(d, n)).isDirectory() ? walk(join(d, n))
    : n.endsWith('.js') ? [join(d, n)] : []));
  return walk(dir).map((path) => ({ path, file: path.slice(dir.length) }));
}

// [{verb, widget, file, line}] of every .js under dir
export function tagsIn(dir) {
  return jsFiles(dir).flatMap(({ path, file }) => tagsOf(readFileSync(path, 'utf8'), file));
}

// [{verb, label, file, line}] of one source text: the label of each tag(…) call's button, the first literal of its button('…') or act('…')
// (null: the node is a variable or another control: control_labels.test.mjs allow-lists those). The label test (control_labels.test.mjs) reads these
export function labelsOf(text, file) {
  const out = [];
  const mask = commentMask(text);
  for (const c of text.matchAll(CALL)) {
    if (mask[c.index]) continue;
    const a = callArgs(text, c.index + c[0].length) ?? [];
    const v = LIT.exec(a.at(-2) ?? '');
    if (!v) continue;
    const lab = /\b(?:button|act)\(\s*(['"`])([^'"`]+)\1/.exec(a[0] ?? ''); // a button(…) or a page's act(…) helper (pitcher.js)
    out.push({ verb: v[1] ?? v[2], label: lab ? lab[2] : null, file, line: text.slice(0, c.index).split('\n').length });
  }
  return out;
}

// the writes of data-verb / data-widget (setAttribute, dataset) in one source text: [{file, line, what}]
// the writes of data-verb / data-widget: the attribute calls with a literal name, and the dataset forms (a dynamic attribute name is out of
// scope: the scanner reads the names written in the source)
const RAW = /(?:setAttribute|removeAttribute|toggleAttribute)\(\s*['"`]data-(?:verb|widget)['"`]|\.dataset(?:\.(?:verb|widget)\s*=(?!=)|\[\s*['"`](?:verb|widget)['"`]\s*\])/g;
export function rawWritesOf(text, file) {
  const mask = commentMask(text);
  return [...text.matchAll(RAW)].filter((m) => !mask[m.index]).map((m) => ({
    file, line: text.slice(0, m.index).split('\n').length, what: /^\w+\(/.test(m[0]) ? `${m[0]})` : m[0],
  }));
}

// every write of a data-verb / data-widget outside the tag helper (web/control/ui.js's tag): a write no tag() call makes checkable
export function rawWritesIn(dir) {
  return jsFiles(dir).filter(({ file }) => file !== 'ui.js')
    .flatMap(({ path, file }) => rawWritesOf(readFileSync(path, 'utf8'), file));
}

// the widget errors: each tag's widget matches the widget its row declares (a row without a widget: nothing to match here)
export function widgetErrors(rows, found) {
  const errs = [];
  for (const t of found) {
    if (t.verb === '?') { errs.push(unreadable(t)); continue; }
    const row = rows.find((r) => r.verb === t.verb);
    if (!row?.widget) continue;
    try {
      if (!pattern(row.widget, row).test(t.widget)) errs.push(`${where(t)}: ${t.verb}: widget ${t.widget}, the table says ${row.widget}`);
    } catch (e) {
      errs.push(`${where(t)}: ${t.verb}: ${e.message}`);
    }
  }
  return errs;
}
