// The control kit scan (tests/control_kit_ast.test.mjs reads it): an acorn AST walk of one web/control module, for the hand-made forms
// the ui kit (hwc/web/ui, re-exported by web/control/ui.js) replaces. A hit is { line, kind, text, fix }: text is the offending node's
// source, trimmed, so an allow-list entry pins that exact text. judge() matches the hits against an allow-list (file -> entries
// { kind, text, why }): each entry covers one hit; a hit with no entry is a violation, an entry with no hit is stale.
// Parsing is the same as tests/web_reach.test.mjs (module, ecmaVersion latest). Strings and comments are not code: a string that names
// a form is text, a comment is nothing. Names are read literally (a.title, a['title'], a[`title`]); a name from a variable is not.
import { readdirSync, readFileSync } from 'node:fs';
import { join, relative } from 'node:path';
import { fileURLToPath } from 'node:url';
import { parse } from 'acorn';

const ROOT = fileURLToPath(new URL('..', import.meta.url));
const CONTROL = join(ROOT, 'web', 'control');
const MAKERS = new Set(['el', 'make']); // the element builders of web/control (hwc's dom.js el; make is the local alias)
const TAGS = new Set(['button', 'input', 'select', 'textarea']);
const HTML = /<(?:button|input|select|textarea)\b/i;
const ON = /^on$/i; // a class token: the state named by class is the kit's aria state, whatever the spelling
const KIT = 'the ui kit (web/control/ui.js)';

/** kind -> the replacement the message names. Only the exception kinds (title write, attr key, on-class) may be allow-listed. */
const FIX = {
  button: `a hand-made button: button(label, onClick, {variant, shape, size, title, attrs}) from ${KIT} (a pressed one: toggle())`,
  input: `a hand-made input: textField, numberField, slider or checkbox from ${KIT} (fields.js, number.js, slider.js)`,
  select: `a hand-made select: select(label, list, value, onChange) from ${KIT} (fields.js)`,
  textarea: `a hand-made textarea: textField({...}) from ${KIT} (fields.js; the kit has no multi-line field: report it, do not raw-DOM it)`,
  createElement: `a DOM node by hand: el(tag, attrs, ...children) from ${KIT} (an icon's markup: svgFrom)`,
  innerHTML: `a control or its markup as a string: el(...) from ${KIT} (an icon's markup: svgFrom)`,
  insertAdjacentHTML: `markup of a control as a string: el(...) from ${KIT} (an icon's markup: svgFrom)`,
  toFixed: `number text by toFixed: num(v, digits), round(v, d) or sig(v, n) from ${KIT} (format.js)`,
  toPrecision: `significant digits by toPrecision: sig(v, n) from ${KIT} (format.js)`,
  'number format': `locale number text by hand: num(v, digits), int(v) or sig(v, n) from ${KIT} (format.js)`,
  'new Option': `an option by hand: select(...) or seg(...) from ${KIT}`,
  'on-class': `a state as the class .on: aria-pressed / aria-checked / aria-expanded / aria-current (toggle(), seg()) from ${KIT}`,
  setAttribute: `a control's disabled or title by attribute: lockNode(ctrl, why) / retitle(node, title) from ${KIT}`,
  'attr key': `disabled or title in el()'s attributes: a kit control takes button(..., {title}) or lockNode / retitle from ${KIT}; a text node keeps it as an allow-listed title`,
  'Object.assign': `disabled, title or a state class set by Object.assign: lockNode(ctrl, why) / retitle(node, title) from ${KIT}`,
  'disabled write': `a direct disabled write: lockNode(ctrl, why) from ${KIT} (lockNode(ctrl, null) unlocks)`,
  'title write': `a direct title write: retitle(node, title) from ${KIT} (a locked control keeps its reason)`,
};
export const EXCEPTION_KINDS = ['title write', 'attr key', 'on-class'];
export const KINDS = Object.keys(FIX);

/** Every ESTree node under n, pre-order (a plain recursion over the tree; 'loc' is skipped). */
export function* walk(n) {
  yield n;
  for (const [k, v] of Object.entries(n)) if (k !== 'loc') for (const c of [v].flat()) if (c && typeof c.type === 'string') yield* walk(c);
}

/** The static text of a string literal or a template literal without ${}; null for anything else (and for no node). */
function staticStr(n) {
  if (!n) return null;
  if (n.type === 'Literal' && typeof n.value === 'string') return n.value;
  if (n.type === 'TemplateLiteral' && n.expressions.length === 0) return n.quasis[0].value.cooked;
  return null;
}
/** The name a member reads: a.b, a['b'], a[`b`]; null for a computed name from a variable. */
function propName(m) {
  if (!m.computed) return m.property.type === 'Identifier' ? m.property.name : null;
  return staticStr(m.property);
}
/** The key of an object-literal property (identifier, string or computed static key), lower-cased; null otherwise. */
function keyName(p) {
  if (p.type !== 'Property') return null;
  const k = !p.computed && p.key.type === 'Identifier' ? p.key.name : staticStr(p.key);
  return k === null ? null : k.toLowerCase();
}
/** Every static string under n: string literals and template chunks (a class list built from pieces still shows its 'on'). */
function strings(n) {
  const out = [];
  for (const x of walk(n)) {
    if (x.type === 'Literal' && typeof x.value === 'string') out.push(x.value);
    else if (x.type === 'TemplateElement') out.push(x.value.cooked ?? '');
  }
  return out;
}
const hasOn = (strs) => strs.some((s) => s.split(/\s+/).some((t) => ON.test(t)));
/** The object literals an argument may be: itself, or a branch of a ?: or a ||/&&. A call or a variable is not one (a known limit). */
function objectsOf(a) {
  if (!a) return [];
  if (a.type === 'ObjectExpression') return [a];
  if (a.type === 'ConditionalExpression') return [...objectsOf(a.consequent), ...objectsOf(a.alternate)];
  if (a.type === 'LogicalExpression') return [...objectsOf(a.left), ...objectsOf(a.right)];
  return [];
}

/** The hits in one module's source, by line. A parse failure is one hit (kind 'parse'): an unreadable module is not a passing one. */
export function scanSource(rel, src) {
  let ast;
  try {
    ast = parse(src, { sourceType: 'module', ecmaVersion: 'latest', locations: true });
  } catch (e) {
    return [{ line: e.loc?.line ?? 1, kind: 'parse', text: '', fix: `${rel} does not parse: ${e.message}` }];
  }
  const hits = [];
  const owner = new Map(); // a callee member -> its call: x.toFixed(2) is reported as the whole call
  const add = (node, kind) => hits.push({ line: node.loc.start.line, kind, text: src.slice(node.start, node.end).trim(), fix: FIX[kind] });

  // el(tag, ...): the tag names a control; the attributes are an object literal at any argument position (or a ?: / || branch).
  function maker(n) {
    const tag = staticStr(n.arguments[0])?.trim().toLowerCase();
    if (tag && TAGS.has(tag)) add(n, tag);
    for (const o of n.arguments.flatMap(objectsOf)) for (const p of o.properties) {
      const k = keyName(p);
      if (k === 'disabled' || k === 'title') add(p, 'attr key');
      else if (k === 'class' && hasOn(strings(p.value))) add(p, 'on-class');
    }
  }
  // x.setAttribute, classList.add, insertAdjacentHTML, Object.assign: a call whose name is the rule.
  function method(n) {
    const c = n.callee, name = propName(c);
    if (name === 'setAttribute' || name === 'removeAttribute' || name === 'toggleAttribute') {
      const attr = staticStr(n.arguments[0])?.toLowerCase();
      if (attr === 'disabled' || attr === 'title') add(n, 'setAttribute');
      else if (attr === 'class' && hasOn(strings(n.arguments[1] ?? n))) add(n, 'on-class');
    } else if (name === 'insertAdjacentHTML') {
      if (HTML.test(strings(n).join('\n'))) add(n, 'insertAdjacentHTML');
    } else if (['add', 'remove', 'toggle', 'replace'].includes(name) && c.object.type === 'MemberExpression' && propName(c.object) === 'classList') {
      const tokens = name === 'toggle' ? n.arguments.slice(0, 1) : name === 'replace' ? n.arguments.slice(0, 2) : n.arguments;
      if (hasOn(tokens.map(staticStr).filter((s) => s !== null))) add(n, 'on-class');
    } else if (name === 'assign' && c.object.type === 'Identifier' && c.object.name === 'Object') {
      for (const o of n.arguments.slice(1).flatMap(objectsOf)) for (const p of o.properties) {
        const k = keyName(p);
        if (k === 'disabled' || k === 'title' || (k === 'class' && hasOn(strings(p.value)))) add(n, 'Object.assign');
      }
    }
  }
  // a member that names a forbidden call or read: createElement, toFixed, toPrecision, toLocaleString, Intl.NumberFormat.
  function member(n) {
    const name = propName(n), at = owner.get(n) ?? n;
    if (name === 'createElement' || name === 'createElementNS') add(at, 'createElement');
    else if (name === 'toFixed' || name === 'toPrecision') add(at, name);
    else if (name === 'toLocaleString' || (name === 'NumberFormat' && n.object.type === 'Identifier' && n.object.name === 'Intl')) add(at, 'number format');
  }
  // a write: disabled, title (any operator), a className with the token on, innerHTML/outerHTML with a control's markup.
  function assign(n) {
    if (n.left.type !== 'MemberExpression') return;
    const name = propName(n.left);
    if (name === 'disabled') add(n, 'disabled write');
    else if (name === 'title') add(n, 'title write');
    else if (name === 'className' && hasOn(strings(n.right))) add(n, 'on-class');
    else if ((name === 'innerHTML' || name === 'outerHTML') && HTML.test(strings(n.right).join('\n'))) add(n, 'innerHTML');
  }

  for (const n of walk(ast)) {
    if (n.type === 'CallExpression') {
      if (n.callee.type === 'MemberExpression') owner.set(n.callee, n);
      if (n.callee.type === 'Identifier' && MAKERS.has(n.callee.name)) maker(n);
      else if (n.callee.type === 'MemberExpression') method(n);
    } else if (n.type === 'NewExpression') {
      if (n.callee.type === 'Identifier' && n.callee.name === 'Option') add(n, 'new Option');
    } else if (n.type === 'MemberExpression') member(n);
    else if (n.type === 'AssignmentExpression') assign(n);
  }
  return hits.sort((a, b) => a.line - b.line);
}

/** Every web/control module (recursive, .js) as a repo-relative path -> its source. */
export function controlSources() {
  const out = new Map();
  for (const f of readdirSync(CONTROL, { recursive: true }).map(String).filter((f) => f.endsWith('.js')).sort()) {
    out.set(`web/control/${f.split('\\').join('/')}`, readFileSync(join(CONTROL, f), 'utf8'));
  }
  return out;
}

/** Match each file's hits against its allow-list entries. violations: a hit with no entry (file:line, kind, the fix, the line).
 *  stale: an entry with no hit left (its line changed or is gone). An entry covers one hit, so two identical lines need two. */
export function judge(sources, allow) {
  const violations = [], stale = [];
  for (const [rel, src] of sources) {
    const entries = (allow[rel] ?? []).map((e) => ({ ...e }));
    for (const h of scanSource(rel, src)) {
      const i = entries.findIndex((e) => e.kind === h.kind && e.text === h.text);
      if (i >= 0) entries.splice(i, 1);
      else violations.push(`${rel}:${h.line} [${h.kind}] ${h.fix}\n    > ${h.text.split('\n')[0]}`);
    }
    for (const e of entries) stale.push(`${rel} [${e.kind}] ${e.text.split('\n')[0]}`);
  }
  for (const rel of Object.keys(allow)) if (!sources.has(rel)) stale.push(`${rel}: no such control module`);
  return { violations, stale };
}
