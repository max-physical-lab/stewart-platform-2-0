// The inline-style guard (Phase 7): the page writes no inline style by hand. A dynamic value (a position, a size, a percent, a colour from
// data) goes through web/control/style.js (setVar: a custom property the stylesheet reads, web/look/geometry.css); a state goes through a
// class or the hidden attribute. The walker (acorn) reads every page module under web/control and fails on:
//   1 a write to an element's style: X.style.prop = …, X.style[k] = …, X.style = …, X.style.cssText = …, Object.assign(X.style, …)
//   2 a call that writes it: X.style.setProperty / removeProperty / X.setAttribute('style', …) (a computed attribute name counts)
//   3 a style attribute in a builder's props: el('div', { style: '…' }) (any object key 'style', literal or computed)
//   4 an alias of the style object: const s = X.style (the alias write is then invisible to rule 1)
//   5 the same attribute by another name: setAttribute / setAttributeNS with 'style' in any case, a computed name
//   6 markup that carries a style attribute: innerHTML / outerHTML / insertAdjacentHTML with a literal or template string containing style=
//   7 the style map and a delete: el.attributeStyleMap (any use), delete el.style.x / delete el.style[k]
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
// the attribute name 'style' in any case (a literal with spaces or capitals is still the attribute)
const isStyleName = (n) => !!n && n.type === 'Literal' && typeof n.value === 'string' && n.value.trim().toLowerCase() === 'style';
// markup a string carries: a style= attribute (any case; a template's text parts; a concatenation's parts)
const carriesStyle = (n) => {
  if (!n) return false;
  if (n.type === 'Literal') return typeof n.value === 'string' && /\bstyle\s*=/i.test(n.value);
  if (n.type === 'TemplateLiteral') return n.quasis.some((q) => /\bstyle\s*=/i.test(q.value.cooked ?? q.value.raw));
  if (n.type === 'BinaryExpression') return carriesStyle(n.left) || carriesStyle(n.right);
  return false;
};
const MARKUP = new Set(['innerHTML', 'outerHTML']);

export function styleHits(src) {
  const hits = [];
  const ast = parse(src, { ecmaVersion: 'latest', sourceType: 'module', locations: true });
  const at = (n, kind, what) => hits.push({ kind, line: n.loc.start.line, what });
  const visit = (n) => {
    if (!n || typeof n.type !== 'string') return;
    if (n.type === 'AssignmentExpression') {
      const l = n.left;
      if (l.type === 'MemberExpression' && MARKUP.has(propName(l)) && carriesStyle(n.right)) at(n, 'style-attr', `${propName(l)} with style=`);
      if (isStyleMember(l)) at(n, 'style-write', '.style = …');
      if (l.type === 'MemberExpression' && isStyleMember(l.object)) at(n, 'style-write', '.style.<prop> = …');
    }
    if (n.type === 'CallExpression') {
      const c = n.callee;
      if (c.type === 'MemberExpression' && isStyleMember(c.object) && ['setProperty', 'removeProperty'].includes(propName(c))) at(n, 'style-call', `.style.${propName(c)}()`);
      if (c.type === 'MemberExpression' && propName(c) === 'setAttribute' && n.arguments[0] && (n.arguments[0].type !== 'Literal' || isStyleName(n.arguments[0]))) at(n, 'style-attr', 'setAttribute(style)');
      if (c.type === 'MemberExpression' && propName(c) === 'setAttributeNS' && n.arguments[1] && (n.arguments[1].type !== 'Literal' || isStyleName(n.arguments[1]))) at(n, 'style-attr', 'setAttributeNS(style)');
      if (c.type === 'MemberExpression' && propName(c) === 'insertAdjacentHTML' && carriesStyle(n.arguments[1])) at(n, 'style-attr', 'insertAdjacentHTML with style=');
      if (c.type === 'MemberExpression' && c.object.name === 'Object' && propName(c) === 'assign' && n.arguments[0] && (isStyleMember(n.arguments[0]))) at(n, 'style-write', 'Object.assign(.style, …)');
    }
    if (n.type === 'UnaryExpression' && n.operator === 'delete' && n.argument.type === 'MemberExpression' && (isStyleMember(n.argument) || isStyleMember(n.argument.object))) at(n, 'style-write', 'delete .style…');
    if (n.type === 'MemberExpression' && propName(n) === 'attributeStyleMap') at(n, 'style-write', '.attributeStyleMap');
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
  ['el.setAttribute("STYLE", v);', 'style-attr'],
  ['el.setAttribute(" Style ", v);', 'style-attr'],
  ['el.setAttributeNS(null, "style", v);', 'style-attr'],
  ['el.setAttributeNS(ns, "STYLE", v);', 'style-attr'],
  ['node.innerHTML = \'<i style="left:1px"></i>\';', 'style-attr'],
  ['node.innerHTML = `<b style="x">${t}</b>`;', 'style-attr'],
  ['node.outerHTML = \'<p STYLE="x"></p>\';', 'style-attr'],
  ['list.insertAdjacentHTML("beforeend", \'<p style="x"></p>\');', 'style-attr'],
  ['el.attributeStyleMap.set("left", v);', 'style-write'],
  ['delete el.style.left;', 'style-write'],
  ['delete el.style[k];', 'style-write'],
];
const LOOKALIKES = [
  ['const w = el.style.width;', null],
  ['el.classList.toggle("away", on); el.hidden = true;', null],
  ['const styles = {}; styles.left = 1;', null],
  ['node.innerHTML = \'<p class="x">no style here</p>\';', null],
  ['el.setAttributeNS(ns, "data-x", v);', null],
  ['el.setAttribute("stylesheet-id", v);', null],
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

// OUT_OF_SCOPE: the evasions the walker cannot see by its rules, documented and pinned as accepted (the test below asserts the walker
// passes each one). A new evasion is a new row here with its reason, not a silent pass.
export const OUT_OF_SCOPE = [
  { src: 'Reflect.set(el.style, "left", v);', why: 'a write through a reflective call: the style object is an argument, not a member write (rule 1 reads member writes only)' },
  { src: 'CSSStyleDeclaration.prototype.setProperty.call(el.style, "--x", v);', why: 'a prototype method applied with .call: the callee is .call, not setProperty on the style object' },
  { src: "el['sty' + 'le'].left = v;", why: 'a computed key built at run time: the name is not a literal, so rule 1 cannot see it (the walker reads written names only)' },
  { src: 'node.innerHTML = html;', why: 'markup held in a variable: the string is not visible at the write, so rule 6 sees no style= (only literal and template strings are read)' },
];

test('the evasions outside the rules are documented, each with a reason, and the walker passes each one (accepted, pinned)', () => {
  assert.ok(OUT_OF_SCOPE.length >= 4, 'the documented evasions');
  for (const e of OUT_OF_SCOPE) {
    assert.ok(e.why.length >= 30, `reason too short: ${e.src}`);
    assert.deepEqual(styleHits(e.src).map((h) => h.kind), [], `an evasion the walker now sees: ${e.src}`);
  }
});
