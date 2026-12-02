// the guard's walker: the hits of one module, each with its enclosing named function (the timer ratchet is per site)
import { parse } from 'acorn';

const LIVE_ROLES = new Set(['status', 'alert']);
const KIT_FEEDBACK = new Set(['note', 'progressRow']);
const KIT_SOURCE = (s) => (/(^|\/)ui(\/index)?\.js$|hwc\/ui\//.test(s) && !/busy/.test(s)) || /hwc\/ui\/status\.js$/.test(s);
const WRITE_PROPS = new Set(['textContent', 'innerHTML', 'innerText', 'outerHTML']);
const WRITE_CALLS = new Set(['set', 'clear', 'refuse', 'show', 'result', 'say', 'failed', 'alert', 'clearSay', 'put', 'stateWord', 'busy', 'busyAnnounce']);
const TIMERS = new Set(['setTimeout', 'setInterval']);

const nameOf = (n) => (!n ? null : n.type === 'Identifier' ? n.name : n.type === 'Literal' ? String(n.value) : null);
const propName = (m) => (m.computed ? (m.property.type === 'Literal' ? String(m.property.value) : null) : m.property.name);

// may the value of a role-like write be a live role? a literal: its word; a conditional or logical: either branch; anything else: yes (unknown)
export function mayLive(n) {
  if (!n) return false;
  if (n.type === 'Literal') return typeof n.value === 'string' && LIVE_ROLES.has(n.value);
  if (n.type === 'TemplateLiteral') return n.expressions.length > 0 || LIVE_ROLES.has(n.quasis[0].value.cooked);
  if (n.type === 'ConditionalExpression') return mayLive(n.consequent) || mayLive(n.alternate);
  if (n.type === 'LogicalExpression') return mayLive(n.left) || mayLive(n.right);
  return true;
}

// every string literal and template text under n (the markup of an innerHTML write)
function textOf(n, out = []) {
  if (!n || typeof n.type !== 'string') return out;
  if (n.type === 'Literal' && typeof n.value === 'string') out.push(n.value);
  if (n.type === 'TemplateElement') out.push(n.value.cooked ?? '');
  for (const k of Object.keys(n)) {
    if (k === 'type' || k === 'loc') continue;
    const v = n[k];
    if (Array.isArray(v)) v.forEach((c) => textOf(c, out));
    else if (v && typeof v === 'object' && typeof v.type === 'string') textOf(v, out);
  }
  return out;
}

// does a timer callback write a message (a text, a hidden flag, or a notice-like call)? the ratchet's repurposing check
function writesMessage(fnNode) {
  let found = false;
  const walk = (n) => {
    if (found || !n || typeof n.type !== 'string') return;
    if (n.type === 'AssignmentExpression' && n.left.type === 'MemberExpression' && WRITE_PROPS.has(propName(n.left))) found = true;
    if (n.type === 'CallExpression' && n.callee.type === 'MemberExpression' && WRITE_CALLS.has(propName(n.callee))) found = true;
    for (const k of Object.keys(n)) {
      if (k === 'type' || k === 'loc') continue;
      const v = n[k];
      if (Array.isArray(v)) v.forEach(walk);
      else if (v && typeof v === 'object' && typeof v.type === 'string') walk(v);
    }
  };
  walk(fnNode);
  return found;
}

export function hitsOf(src) {
  const ast = parse(src, { ecmaVersion: 'latest', sourceType: 'module', locations: true });
  const hits = [];
  const kitNs = new Set();
  // first pass: namespace imports of the kit (import * as ui from …)
  const pre = (n) => {
    if (!n || typeof n.type !== 'string') return;
    if (n.type === 'ImportDeclaration' && KIT_SOURCE(n.source.value)) for (const s of n.specifiers) if (s.type === 'ImportNamespaceSpecifier') kitNs.add(s.local.name);
    for (const k of Object.keys(n)) { if (k === 'type' || k === 'loc') continue; const v = n[k]; if (Array.isArray(v)) v.forEach(pre); else if (v && typeof v === 'object' && typeof v.type === 'string') pre(v); }
  };
  pre(ast);
  const at = (n, kind, what, extra = {}) => hits.push({ kind, line: n.loc.start.line, what, ...extra });
  const visit = (n, fn) => {
    if (!n || typeof n.type !== 'string') return;
    let f = fn;
    if (n.type === 'FunctionDeclaration' || n.type === 'FunctionExpression' || n.type === 'ArrowFunctionExpression') f = n.id?.name ?? fn;
    if (n.type === 'VariableDeclarator' && n.id.type === 'Identifier' && n.init && /Function|Arrow/.test(n.init.type)) f = n.id.name;
    if (n.type === 'Property' && !n.computed && n.key.type === 'Identifier' && n.value && /Function|Arrow/.test(n.value.type)) f = n.key.name;
    if (n.type === 'Property' && !n.computed) {
      const k = nameOf(n.key);
      if (k === 'role' && mayLive(n.value)) at(n, 'role', `role: ${n.value.type === 'Literal' ? `'${n.value.value}'` : '<computed>'}`);
      if (k === 'aria-live' && !(n.value.type === 'Literal' && n.value.value === 'off')) at(n, 'aria-live', 'aria-live');
    }
    if (n.type === 'Property' && n.computed && n.key.type === 'Literal' && n.key.value === 'role' && mayLive(n.value)) at(n, 'role', 'role (computed key)');
    if (n.type === 'AssignmentExpression' && n.left.type === 'MemberExpression') {
      const p = propName(n.left);
      if (p === 'role' && mayLive(n.right)) at(n, 'role', '.role = …');
      if (p === 'ariaLive' && !(n.right.type === 'Literal' && n.right.value === 'off')) at(n, 'aria-live', '.ariaLive = …');
      if (p === 'aria-live' && !(n.right.type === 'Literal' && n.right.value === 'off')) at(n, 'aria-live', `[aria-live] = …`);
      if (n.left.computed && !['Literal'].includes(n.left.property.type) && n.right.type === 'Literal' && LIVE_ROLES.has(n.right.value)) at(n, 'role', 'computed member = live role');
      if (WRITE_PROPS.has(p) && textOf(n.right).some((t) => /\brole\s*=|aria-live/i.test(t))) at(n, 'role', `${p} with a live attribute`);
    }
    if (n.type === 'AssignmentExpression' && n.left.type === 'MemberExpression' && !n.left.computed && n.left.property.name === 'textContent') at(n, 'text-write', 'textContent =', { fn: f });
    if (n.type === 'CallExpression' && n.callee.type === 'MemberExpression') {
      const m = propName(n.callee);
      if (m === 'setAttribute') {
        const name = n.arguments[0]?.type === 'Literal' ? n.arguments[0].value : null;
        if (name === null) at(n, 'role', 'setAttribute(<computed name>, …)');
        else if (name === 'role' && mayLive(n.arguments[1])) at(n, 'role', "setAttribute('role', live)");
        else if (name === 'aria-live' && !(n.arguments[1]?.type === 'Literal' && n.arguments[1].value === 'off')) at(n, 'aria-live', 'setAttribute aria-live');
      }
      if (m === 'insertAdjacentHTML' && textOf(n.arguments[1]).some((t) => /\brole\s*=|aria-live/i.test(t))) at(n, 'role', 'insertAdjacentHTML with a live attribute');
      if (kitNs.size && n.callee.object.type === 'Identifier' && kitNs.has(n.callee.object.name) && KIT_FEEDBACK.has(m)) at(n, 'kit-feedback', `${n.callee.object.name}.${m}()`);
    }
    if (n.type === 'MemberExpression' && kitNs.size && n.object.type === 'Identifier' && kitNs.has(n.object.name) && KIT_FEEDBACK.has(propName(n))) at(n, 'kit-feedback', `${n.object.name}.${propName(n)}`);
    if (n.type === 'ImportDeclaration' && KIT_SOURCE(n.source.value)) {
      for (const s of n.specifiers) if (s.type === 'ImportSpecifier' && KIT_FEEDBACK.has(s.imported.name)) at(s, 'kit-feedback', `import ${s.imported.name}`);
    }
    if (n.type === 'ImportDeclaration' && /hwc\/ui\/status\.js$/.test(n.source.value)) at(n, 'kit-feedback', `import from ${n.source.value}`);
    if (n.type === 'CallExpression') {
      const c = n.callee;
      const timer = (c.type === 'Identifier' && TIMERS.has(c.name)) || (c.type === 'MemberExpression' && TIMERS.has(propName(c)));
      if (timer && n.arguments[0] && writesMessage(n.arguments[0])) at(n, 'timer-writes', 'a timer whose callback writes a message (notice show(ms) is the form)', { fn: f });
    }
    if (n.type === 'Identifier' && TIMERS.has(n.name)) at(n, 'timer', n.name, { fn: f }); // every reference: a call or a default parameter (later = setTimeout)
    if (n.type === 'MemberExpression' && !n.computed && TIMERS.has(n.property.name)) at(n, 'timer', n.property.name, { fn: f });
    for (const k of Object.keys(n)) { if (k === 'type' || k === 'loc') continue; const v = n[k]; if (Array.isArray(v)) v.forEach((c) => visit(c, f)); else if (v && typeof v === 'object' && typeof v.type === 'string') visit(v, f); }
  };
  visit(ast, '<module>');
  return hits;
}
