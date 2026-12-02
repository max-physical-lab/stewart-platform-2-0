// The inline-style guard (Phase 7): the page writes no inline style by hand. A dynamic value (a position, a size, a percent, a colour from
// data) goes through web/control/style.js (setVar: a custom property the stylesheet reads, web/look/geometry.css); a state goes through a
// class or the hidden attribute. The walker (acorn) reads every page module under web/control and fails on:
//   1 a write to an element's style: X.style.prop = …, X.style[k] = …, X.style = …, X.style.cssText = …, Object.assign(X.style, …)
//   2 a call that writes it: X.style.setProperty / removeProperty / X.setAttribute('style', …) (a computed attribute name counts)
//   3 a style attribute in a builder's props: el('div', { style: '…' }) (any object key 'style', literal or computed)
//   4 an alias of the style object: const s = X.style (the alias write is then invisible to rule 1)
// Allowed: reads (X.style.width in a getter), and the one writer, style.js, whose two calls are the allow-list below.
// Limits, stated: rules 1 and 4 see the names the code writes; a style object passed through a helper's argument is not traced.
import assert from 'node:assert/strict';
import { readdirSync, readFileSync, statSync } from 'node:fs';
import { join, relative } from 'node:path';
import { fileURLToPath } from 'node:url';
import test from 'node:test';
import { parse } from 'acorn';

const CONTROL = fileURLToPath(new URL('../web/control/', import.meta.url));
const WRITER = 'style.js';
// the one writer's calls: a custom property set or unset (the value is data, the name is a --variable checked at run time)
const ALLOW = [
  { file: WRITER, what: '.style.setProperty()', why: 'the page\'s one inline writer: a custom property (--name) the stylesheet reads' },
  { file: WRITER, what: '.style.removeProperty()', why: 'the same writer: an unset value removes the property, so the stylesheet\'s value applies' },
];

// rule 5: a colour written as a literal (a hex, rgb(), hsl()) in page code: a colour is a token (token('--name')) or a var(--name), never a literal
const COLOR = /^#(?:[0-9a-f]{3,4}|[0-9a-f]{6}|[0-9a-f]{8})$|^(?:rgba?|hsla?)\(/i;
const isNode = (v) => v && typeof v === 'object' && typeof v.type === 'string';
const propName = (m) => (m.computed ? (m.property.type === 'Literal' ? String(m.property.value) : null) : m.property.name);
const isStyleMember = (n) => n.type === 'MemberExpression' && propName(n) === 'style';

export function styleHits(src) {
  const hits = [];
  const ast = parse(src, { ecmaVersion: 'latest', sourceType: 'module', locations: true });
  const at = (n, kind, what) => hits.push({ kind, line: n.loc.start.line, what });
  const visit = (n) => {
    if (!n || typeof n.type !== 'string') return;
    if (n.type === 'AssignmentExpression') {
      const l = n.left;
      if (isStyleMember(l)) at(n, 'style-write', '.style = …');
      if (l.type === 'MemberExpression' && isStyleMember(l.object)) at(n, 'style-write', '.style.<prop> = …');
    }
    if (n.type === 'CallExpression') {
      const c = n.callee;
      if (c.type === 'MemberExpression' && isStyleMember(c.object) && ['setProperty', 'removeProperty'].includes(propName(c))) at(n, 'style-call', `.style.${propName(c)}()`);
      if (c.type === 'MemberExpression' && propName(c) === 'setAttribute' && n.arguments[0] && (n.arguments[0].type !== 'Literal' || n.arguments[0].value === 'style')) at(n, 'style-attr', 'setAttribute(style)');
      if (c.type === 'MemberExpression' && c.object.name === 'Object' && propName(c) === 'assign' && n.arguments[0] && (isStyleMember(n.arguments[0]))) at(n, 'style-write', 'Object.assign(.style, …)');
    }
    if (n.type === 'Property' && (n.key.type === 'Identifier' ? n.key.name : n.key.value) === 'style' && !n.computed) at(n, 'style-attr', 'a style attribute in props');
    if (n.type === 'Property' && n.computed && n.key.type === 'Literal' && n.key.value === 'style') at(n, 'style-attr', 'a style attribute in props');
    if (n.type === 'Literal' && typeof n.value === 'string' && COLOR.test(n.value.trim())) at(n, 'color-literal', n.value);
    if (n.type === 'VariableDeclarator' && n.init && isStyleMember(n.init)) at(n, 'style-alias', `const ${n.id.name ?? '…'} = …style`);
    for (const k of Object.keys(n)) {
      if (k === 'type' || k === 'loc') continue;
      const v = n[k];
      if (Array.isArray(v)) v.forEach(visit);
      else if (isNode(v)) visit(v);
    }
  };
  visit(ast);
  return hits;
}

function files(dir, out = []) {
  for (const name of readdirSync(dir)) {
    const p = join(dir, name);
    if (statSync(p).isDirectory()) files(p, out);
    else if (name.endsWith('.js')) out.push(p);
  }
  return out;
}

export function styleFindings(rel, src) {
  const hits = styleHits(src);
  const allowed = (h) => rel.endsWith(WRITER) && ALLOW.some((a) => a.what === h.what);
  return hits.filter((h) => !allowed(h)).map((h) => `${rel}:${h.line} [${h.kind}] ${h.what}`);
}

test('the page writes no colour literal: a colour is a token', () => {
  const found = files(CONTROL).flatMap((f) => styleHits(readFileSync(f, 'utf8')).filter((h) => h.kind === 'color-literal')
    .map((h) => `${relative(CONTROL, f)}:${h.line} ${h.what}`));
  assert.deepEqual(found, [], 'a colour is token(\'--name\') or var(--name)');
});

test('the page writes no inline style by hand: a dynamic value goes through style.js, a state through a class or hidden', () => {
  const found = files(CONTROL).flatMap((f) => styleFindings(relative(CONTROL, f), readFileSync(f, 'utf8')));
  assert.deepEqual(found, [], 'use setVar (style.js) for a value, a class or el.hidden for a state');
});

test('the allow-list holds only the one writer\'s calls, each with its reason', () => {
  assert.ok(ALLOW.length <= 5, 'at most five raw inline writes, each reasoned');
  for (const a of ALLOW) assert.ok(a.why.length >= 30, `reason too short: ${a.what}`);
});

// The self-check: each mutant is caught by its rule; each look-alike passes.
const MUTANTS = [
  ["el.style.left = '1px';", 'style-write'],
  ["el.style = 'color: red';", 'style-write'],
  ["el.style[k] = v;", 'style-write'],
  ["el.style.cssText = 'x';", 'style-write'],
  ["Object.assign(el.style, { left: '1px' });", 'style-write'],
  ["el.style.setProperty('--x', v);", 'style-call'],
  ["el.style.removeProperty('--x');", 'style-call'],
  ["el.setAttribute('style', 'left:1px');", 'style-attr'],
  ["el.setAttribute(name, v);", 'style-attr'],
  ["el('div', { class: 'x', style: 'visibility: hidden' });", 'style-attr'],
  ["el('div', { ['style']: 'x' });", 'style-attr'],
  ["const s = el.style; s.left = '1px';", 'style-alias'],
  ["const c = token('--x') || '#f00';", 'color-literal'],
  ["el.style.color = 'rgb(1, 2, 3)';", 'color-literal'],
  ["window.el.style.width = w;", 'style-write'],
];
const LOOKALIKES = [
  ['const w = el.style.width;', null],
  ['el.classList.toggle("away", on); el.hidden = true;', null],
  ['const styles = {}; styles.left = 1;', null],
  ['setVar(el, "--x", v);', null],
  ['el.dataset.size = s;', null],
  ['const x = { class: "a", hidden: "" };', null],
  ["const label = '#1 item';", null],
];

test('the guard catches every mutant and passes every look-alike (the self-check)', () => {
  for (const [src, kind] of MUTANTS) {
    const kinds = styleHits(src).map((h) => h.kind);
    assert.ok(kinds.includes(kind), `mutant not caught as ${kind}: ${src} (got ${kinds})`);
  }
  for (const [src] of LOOKALIKES) assert.deepEqual(styleHits(src).map((h) => h.kind), [], `look-alike flagged: ${src}`);
});
