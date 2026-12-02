// The control kit scan (tests/control_kit_ast.test.mjs reads it): an acorn AST walk of one web/control module, for the hand-made forms
// the ui kit (hwc/web/ui, re-exported by web/control/ui.js) replaces. A hit is { line, kind, text, fix }: text is the offending node's
// source, trimmed, so an allow-list entry pins that exact text. judge() matches the hits against an allow-list (file -> entries
// { kind, text, why }): each entry covers one hit; a hit with no entry is a violation, an entry with no hit is stale.
// Parsing is the same as tests/web_reach.test.mjs (module, ecmaVersion latest). Strings and comments are not code: a string that names
// a form is text, a comment is nothing. Names are read literally (a.title, a['title'], a[`title`]); a name from a variable is not.
// Kinds: the markup (button, input, select, textarea, createElement, innerHTML, insertAdjacentHTML), the number text (toFixed,
// toPrecision, number format), the state as a class (on-class), the write or attribute of a control's disabled and title (attr key,
// setAttribute, Object.assign, disabled write, title write), a state option (new Option), clickable (a click or key handler on a
// hand-made node: an attribute, a member write, an addEventListener), role (a control role or a tab stop), lock-bypass (aria-disabled,
// inert, a pointer-events none), and kit-attrs (a kit control's attrs object carrying any of those, or a handler).
// Known limits (read as limits, a reviewer reads them): a destructured builtin (const {toFixed} = Number.prototype); markup or a style
// value held in a variable (innerHTML = html, role: r, addEventListener(name, f), {attrs: cond ? {...} : {}}); a dynamic tag.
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
const HANDLER = /^on[a-z]+$/; // an attribute or property that is an event handler (lower-cased key)
const CLICK_PROPS = new Set(['onclick', 'onkeydown', 'onkeyup', 'onkeypress', 'ondblclick']);
const CLICK_EVENTS = new Set(['click', 'dblclick', 'keydown', 'keyup', 'keypress']);
const ROLES = new Set(['button', 'option', 'menuitem', 'menuitemcheckbox', 'menuitemradio', 'tab', 'switch', 'checkbox', 'radio', 'link', 'slider', 'spinbutton']);
const LOCK_ATTRS = new Set(['aria-disabled', 'inert']);
const NO_POINTER = /pointer-events\s*:\s*none/i;
const KIT_CALLS = new Set(['button', 'toggle', 'seg', 'select', 'checkbox', 'numberField', 'slider', 'textField']);
const KIT = 'the ui kit (web/control/ui.js)';

/** kind -> the replacement the message names. Only the exception kinds may be allow-listed (EXCEPTION_KINDS). */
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
  setAttribute: `a control's disabled, title or aria-busy by attribute: lockNode(ctrl, why) / retitle(node, title) / busy(node, text) from ${KIT}`,
  'attr key': `disabled, title or aria-busy in el()'s attributes: a kit control takes button(..., {title}), lockNode / retitle, or busy(node, text) from ${KIT}; a text node keeps it as an allow-listed title`,
  'Object.assign': `disabled, title or a state class set by Object.assign: lockNode(ctrl, why) / retitle(node, title) from ${KIT}`,
  'disabled write': `a direct disabled write: lockNode(ctrl, why) from ${KIT} (lockNode(ctrl, null) unlocks)`,
  'title write': `a direct title write: retitle(node, title) from ${KIT} (a locked control keeps its reason)`,
  clickable: `a click or key handler on a hand-made node: a kit control's onClick (button, toggle, seg, select) from ${KIT}; a listbox of options is a seg or a kit button list`,
  role: `a control role or a tab stop on a hand-made node: the kit control that has it (button, toggle, seg, slider, checkbox) from ${KIT}`,
  'lock-bypass': `a lock by aria-disabled, inert or pointer-events: lockNode(ctrl, why) from ${KIT} (the kit's lock keeps the reason visible)`,
  'kit-attrs': `a kit control's attrs carrying a forbidden key (disabled, title, aria-disabled, class on, role, tabindex, a handler): the kit's own option (title, variant, lockNode) from ${KIT}`,
};
export const EXCEPTION_KINDS = ['title write', 'attr key', 'on-class', 'clickable', 'role', 'lock-bypass'];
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
// a static -1 (a number, or the string) takes a node out of the tab order. Attribute-form -1 on a kit button's attrs is the only exemption:
// palette rows are options of a listbox-like list whose input owns keyboard focus. Every other control and every hand-made node: a hit.
function isNegOne(n) {
  if (!n) return false;
  if (n.type === 'UnaryExpression' && n.operator === '-' && n.argument.type === 'Literal' && n.argument.value === 1) return true;
  return (n.type === 'Literal' && (n.value === -1 || n.value === '-1')) || staticStr(n) === '-1';
}
const hasOn = (strs) => strs.some((s) => s.split(/\s+/).some((t) => ON.test(t)));
const noPointer = (strs) => strs.some((s) => NO_POINTER.test(s));
/** The object literals an argument may be: itself, or a branch of a ?: or a ||/&&. A call or a variable is not one (a known limit). */
function objectsOf(a) {
  if (!a) return [];
  if (a.type === 'ObjectExpression') return [a];
  if (a.type === 'ConditionalExpression') return [...objectsOf(a.consequent), ...objectsOf(a.alternate)];
  if (a.type === 'LogicalExpression') return [...objectsOf(a.left), ...objectsOf(a.right)];
  return [];
}
/** The kind of a hand-made element's attribute that a kit control must not carry on a hand-made node, or null (click, role, lock). */
function nodeAttrKind(p) {
  const k = keyName(p);
  if (k === null) return null;
  if (CLICK_PROPS.has(k)) return 'clickable';
  if (k === 'role') return ROLES.has(staticStr(p.value)) ? 'role' : null;
  if (k === 'tabindex') return 'role';
  if (LOCK_ATTRS.has(k) || (k === 'style' && noPointer(strings(p.value)))) return 'lock-bypass';
  return null;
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
      if (k === 'disabled' || k === 'title' || k === 'aria-busy') add(p, 'attr key');
      else if (k === 'class' && hasOn(strings(p.value))) add(p, 'on-class');
      else if (nodeAttrKind(p)) add(p, nodeAttrKind(p));
    }
  }
  // a kit control (button, toggle, ...): its attrs object carries no disabled, title, aria-disabled, class on, role, tabindex or handler.
  function kit(n) {
    const isButton = n.callee.name === 'button';
    for (const o of n.arguments.flatMap(objectsOf)) for (const p of o.properties) {
      if (keyName(p) !== 'attrs') continue;
      for (const a of objectsOf(p.value)) for (const q of a.properties) {
        const k = keyName(q);
        if (k === 'disabled' || k === 'title' || k === 'aria-disabled' || k === 'role' || (k === 'tabindex' && !(isButton && isNegOne(q.value))) || (k && HANDLER.test(k))
          || (k === 'class' && hasOn(strings(q.value)))) add(q, 'kit-attrs');
      }
    }
  }
  // x.setAttribute, classList.add, insertAdjacentHTML, Object.assign, addEventListener: a call whose name is the rule.
  function method(n) {
    const c = n.callee, name = propName(c);
    const arg0 = staticStr(n.arguments[0])?.toLowerCase();
    if (name === 'setAttribute' || name === 'removeAttribute' || name === 'toggleAttribute') {
      if (arg0 === 'disabled' || arg0 === 'title' || arg0 === 'aria-busy') add(n, 'setAttribute');
      else if (arg0 === 'class' && hasOn(strings(n.arguments[1] ?? n))) add(n, 'on-class');
      else if (name === 'setAttribute' && arg0 === 'role' && ROLES.has(staticStr(n.arguments[1]))) add(n, 'role');
      else if (name === 'setAttribute' && arg0 === 'tabindex') add(n, 'role');
      else if (name === 'toggleAttribute' && arg0 === 'tabindex') add(n, 'role');
      else if (name !== 'removeAttribute' && (LOCK_ATTRS.has(arg0) || (arg0 === 'style' && noPointer(strings(n.arguments[1] ?? n))))) add(n, 'lock-bypass');
    } else if (name === 'setProperty' && arg0 === 'pointer-events' && staticStr(n.arguments[1]) === 'none') {
      add(n, 'lock-bypass');
    } else if (name === 'addEventListener' && arg0 !== undefined && CLICK_EVENTS.has(arg0)) {
      add(n, 'clickable');
    } else if (name === 'insertAdjacentHTML') {
      if (HTML.test(strings(n).join('\n'))) add(n, 'insertAdjacentHTML');
    } else if (['add', 'remove', 'toggle', 'replace'].includes(name) && c.object.type === 'MemberExpression' && propName(c.object) === 'classList') {
      const tokens = name === 'toggle' ? n.arguments.slice(0, 1) : name === 'replace' ? n.arguments.slice(0, 2) : n.arguments;
      if (hasOn(tokens.map(staticStr).filter((s) => s !== null))) add(n, 'on-class');
    } else if (name === 'assign' && c.object.type === 'Identifier' && c.object.name === 'Object') {
      for (const o of n.arguments.slice(1).flatMap(objectsOf)) for (const p of o.properties) {
        const k = keyName(p);
        if (k === 'disabled' || k === 'title' || (k === 'class' && hasOn(strings(p.value)))) add(n, 'Object.assign');
        else if (k === 'tabindex') add(p, 'role');
        else if (k === 'role' && ROLES.has(staticStr(p.value))) add(p, 'role');
        else if (k === 'ariarole' && ROLES.has(staticStr(p.value))) add(p, 'role');
        else if (k === 'inert' || k === 'ariadisabled') add(p, 'lock-bypass');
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
  // a write: disabled, title (any operator; a dataset key is a data attribute, not a title), a className with the token on,
  // innerHTML/outerHTML with a control's markup, a handler property, a pointer-events none on the style, a cssText that carries one.
  function assign(n) {
    if (n.left.type !== 'MemberExpression') return;
    const name = propName(n.left);
    const onDataset = n.left.object.type === 'MemberExpression' && propName(n.left.object) === 'dataset';
    if (name === 'disabled') add(n, 'disabled write');
    else if (name === 'title' && !onDataset) add(n, 'title write');
    else if (name === 'className' && hasOn(strings(n.right))) add(n, 'on-class');
    else if ((name === 'innerHTML' || name === 'outerHTML') && HTML.test(strings(n.right).join('\n'))) add(n, 'innerHTML');
    else if (name && CLICK_PROPS.has(name.toLowerCase())) add(n, 'clickable');
    else if (name === 'pointerEvents' && staticStr(n.right) === 'none') add(n, 'lock-bypass');
    else if (name === 'cssText' && noPointer(strings(n.right))) add(n, 'lock-bypass');
    else if (name === 'tabIndex') add(n, 'role');
    else if ((name === 'role' || name === 'ariaRole') && ROLES.has(staticStr(n.right))) add(n, 'role');
    else if (name === 'inert' || name === 'ariaDisabled') add(n, 'lock-bypass');
  }

  for (const n of walk(ast)) {
    if (n.type === 'CallExpression') {
      if (n.callee.type === 'MemberExpression') owner.set(n.callee, n);
      if (n.callee.type === 'Identifier' && MAKERS.has(n.callee.name)) maker(n);
      else if (n.callee.type === 'Identifier' && KIT_CALLS.has(n.callee.name)) kit(n);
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
