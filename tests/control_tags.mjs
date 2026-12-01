// The page's data-verb tags, read from the sources: ui.js's tag(node, 'type.action', 'widget') calls (the last two arguments, found by
// scanning the call's parentheses, so a nested call's arguments are not taken) and 'data-verb': …, 'data-widget': … pairs in an el()
// call. A template literal's ${…} reads as a digit (norm); a widget with placeholders reads as the table means them (pattern: <leg> a
// digit, ± + or -, <source> manual|board|skip, any other <…> a slug). No tests here: the importers (control_verbs.test.mjs,
// control_calibrate.test.mjs) run them.
import { readFileSync, readdirSync, statSync } from 'node:fs';
import { join } from 'node:path';

const CALL = /(?<!function )\btag\(/g;
const PAIR = /'data-verb': '(\w+(?:\.\w+)*)', 'data-widget': '([^']*)'/g;
const LIT = /^(?:'([^']*)'|`([^`]*)`)$/;
const PH = { '±': '[+-]', '<leg>': '\\d', '<source>': '(?:manual|board|skip)' };

export const norm = (w) => w.replace(/\$\{[^}]*\}/g, '0');
export const isPattern = (w) => /<\w+>|±/.test(w);
export const pattern = (w) => new RegExp('^' + w.split(/(<\w+>|±)/).map((p) => PH[p] ?? (/^<\w+>$/.test(p) ? '[\\w-]+' :
  p.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'))).join('') + '$');

// the index just past the string literal that opens at text[i]
function skipString(text, i) {
  const q = text[i];
  for (let j = i + 1; j < text.length; j++) {
    if (text[j] === '\\') j++;
    else if (text[j] === q) return j + 1;
  }
  return text.length;
}

// the top-level arguments of the call whose '(' is just before text[i] (source text; comments, strings and brackets respected)
function callArgs(text, i) {
  const out = [];
  let depth = 0, cur = '';
  for (; i < text.length; i++) {
    const c = text[i];
    if (c === '/' && text[i + 1] === '/') { const e = text.indexOf('\n', i); i = e < 0 ? text.length : e; continue; }
    if (c === '/' && text[i + 1] === '*') { const e = text.indexOf('*/', i + 2); i = e < 0 ? text.length : e + 1; continue; }
    if (c === "'" || c === '"' || c === '`') { const e = skipString(text, i); cur += text.slice(i, e); i = e - 1; continue; }
    if ('([{'.includes(c)) depth++;
    else if (')]}'.includes(c)) {
      if (depth === 0) return [...out, cur.trim()].filter(Boolean);
      depth--;
    } else if (c === ',' && depth === 0) { out.push(cur.trim()); cur = ''; continue; }
    cur += c;
  }
  return null;
}

// [{verb, widget, file}] of every .js under dir (file: relative to dir); a tag whose verb or widget is not a literal has verb '?'
export function tagsIn(dir) {
  const out = [];
  const walk = (d) => readdirSync(d).flatMap((n) => (statSync(join(d, n)).isDirectory() ? walk(join(d, n)) : n.endsWith('.js') ? [join(d, n)] : []));
  for (const f of walk(dir)) {
    const text = readFileSync(f, 'utf8'), file = f.slice(dir.length);
    for (const c of text.matchAll(CALL)) {
      const [verb, widget] = (callArgs(text, c.index + c[0].length) ?? []).slice(-2);
      const v = LIT.exec(verb ?? ''), w = LIT.exec(widget ?? '');
      out.push(v && w ? { verb: v[1] ?? v[2], widget: norm(w[1] ?? w[2]), file } : { verb: '?', widget: widget ?? '', file });
    }
    for (const m of text.matchAll(PAIR)) out.push({ verb: m[1], widget: m[2], file });
  }
  return out;
}

// the widget errors: each tag's widget matches the widget its row declares (rows without a widget: nothing to match)
export function widgetErrors(rows, found) {
  const errs = [];
  for (const t of found) {
    const row = rows.find((r) => r.verb === t.verb);
    if (row?.widget && !pattern(row.widget).test(t.widget)) errs.push(`${t.file}: ${t.verb}: widget ${t.widget}, the table says ${row.widget}`);
  }
  return errs;
}
