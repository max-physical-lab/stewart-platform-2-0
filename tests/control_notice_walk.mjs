// the guard's walker: the hits of one module, each with its enclosing named function (the timer ratchet is per site, the text writes are
// recorded by their target expression). Acorn reads the code as written; a dynamic key or a markup value that is not a literal is a hit
// by itself (the walker cannot tell what it holds), so it has to be recorded or routed through notice/.
// Sinks (round 3): a text written through any of TEXT_CALLS (append, appendChild, insertBefore, insertAdjacentText, insertNode, …) with a string,
// createTextNode or String() argument; nodeValue and .data; aria-label and title values. A markup or an attribute node (createContextualFragment,
// setAttributeNode) is a role hit. The deliberate evasions are listed in OUT_OF_SCOPE (the end of this file).
import { parse, tokenizer } from 'acorn';

const LIVE_ROLES = new Set(['status', 'alert']);
const KIT_FEEDBACK = new Set(['note', 'progressRow']);
const KIT_SOURCE = (s) => (/(^|\/)ui(\/index)?\.js$|hwc\/ui\//.test(s) && !/busy/.test(s)) || /hwc\/ui\/status\.js$/.test(s);
// a write of one of these puts text (or markup) into a node: a message, a label, a data cell (recorded per site in ALLOW_TEXT)
const TEXT_PROPS = new Set(['textContent', 'innerText', 'nodeValue', 'data']); // (.data: a Text node's words; nodeValue: a text node's value)
const MARKUP_PROPS = new Set(['innerHTML', 'outerHTML']);
const ROLE_PROPS = new Set(['role', 'ariaLive', 'aria-live', 'ariaAtomic', 'aria-atomic']);
// the live-region attributes: a write of one of these by name (setAttribute, setAttributeNS, .attributes) is a role hit whatever its value
const LIVE_ATTRS = new Set(['role', 'aria-live', 'aria-atomic']);
// a call that adds text or nodes; a string literal among its arguments is text
const TEXT_CALLS = new Set(['replaceChildren', 'append', 'prepend', 'before', 'after', 'appendChild', 'insertBefore', 'replaceChild', 'insertAdjacentText', 'insertNode']);
// the attribute-carrying sinks: a live role made through an attribute node is a role (createAttribute, setAttributeNode)
const ATTR_NODE_CALLS = new Set(['setAttributeNode', 'setAttributeNodeNS']);
// the accessible name and the tooltip: a message in either is a text write (a non-literal one or a words literal)
const NAME_ATTRS = new Set(['aria-label', 'title']);
// the markup a fragment parser builds (Range.createContextualFragment, DOMParser): its markup may carry a live role, unknown here
const MARKUP_CALLS = new Set(['createContextualFragment']);
// the message writers of the page's own modules (a call on any object): a timer that makes one of these writes is not a timer
const WRITE_CALLS = new Set(['set', 'clear', 'refuse', 'show', 'result', 'say', 'failed', 'alert', 'clearSay', 'put', 'stateWord', 'busy', 'busyAnnounce']);
// a bare call (put(), showRefusal()) in a timer's callback that names a message writer
const MESSAGE_FN = /^(put|say|show|refus|alert|note|notice|message|failed|paint|write|text|flash|announce)/i;
// the timers: each site is recorded (ALLOW_TIMERS); a deferred callback of any of these may not write a message (ratchet, below)
const TIMERS = new Set(['setTimeout', 'setInterval']);
const DEFERRED = new Set([...TIMERS, 'queueMicrotask', 'requestAnimationFrame']);

// the normalized token stream of a value's source: its tokens, whitespace and comments dropped, a string literal by its value (quote style
// is not a difference). A pin (ALLOW_TEXT rhs) and a site are compared by it, so reformatting never changes a record (quotes, ?: spacing, the
// inside of ${ }, comments)
export function canonOf(text) {
  let out = '', prev = '';
  for (const t of tokenizer(text, { ecmaVersion: 'latest' })) {
    const label = t.type.label;
    if (label === 'eof') break;
    const piece = label === 'string' ? JSON.stringify(t.value) : label === 'name' || label === 'num' ? String(t.value) : label === 'template' ? '`' + t.value + '`' : (t.type.keyword ?? label);
    out += (/\w$/.test(prev) && /^\w/.test(piece) ? ' ' : '') + piece;
    prev = piece;
  }
  return out;
}
// the member targets of a destructuring pattern (nested; a default or a rest keeps its target)
const patternTargets = (p) => {
  if (!p) return [];
  if (p.type === 'MemberExpression') return [p];
  if (p.type === 'ArrayPattern') return p.elements.flatMap(patternTargets);
  if (p.type === 'ObjectPattern') return p.properties.flatMap((q) => patternTargets(q.type === 'RestElement' ? q.argument : q.value));
  if (p.type === 'AssignmentPattern') return patternTargets(p.left);
  if (p.type === 'RestElement') return patternTargets(p.argument);
  return [];
};
const nameOf = (n) => (!n ? null : n.type === 'Identifier' ? n.name : n.type === 'Literal' ? String(n.value) : null);
// the property a member reads or writes: its name, or the literal of a computed key; null for a key the walker cannot read
const propName = (m) => (m.computed ? (m.property.type === 'Literal' ? String(m.property.value) : null) : m.property.name);
const kids = (n, f) => { for (const k of Object.keys(n)) { if (k === 'type' || k === 'loc' || k === 'start' || k === 'end') continue; const v = n[k]; if (Array.isArray(v)) v.forEach((c) => c && typeof c.type === 'string' && f(c)); else if (v && typeof v.type === 'string') f(v); } };

// may the value of a role-like write be a live role? a literal: its word; a conditional or logical: either branch; anything else: yes (unknown)
// unknownLive: what an unknown value (an identifier, a call) counts as; a role key or a role write takes it live (true), a dynamic key
// (a computed key, whose value is taken as a write already) does not (false)
export function mayLive(n, unknownLive = true) {
  if (!n) return false;
  if (n.type === 'Literal') return typeof n.value === 'string' && LIVE_ROLES.has(n.value);
  if (n.type === 'TemplateLiteral') return n.expressions.length > 0 || LIVE_ROLES.has(n.quasis[0].value.cooked);
  if (n.type === 'ConditionalExpression') return mayLive(n.consequent, unknownLive) || mayLive(n.alternate, unknownLive);
  if (n.type === 'LogicalExpression') return mayLive(n.left, unknownLive) || mayLive(n.right, unknownLive);
  return unknownLive;
}

// is a markup value a literal with no live attribute? (an unknown value may carry one)
const markupLive = (n) => {
  if (!n) return true;
  if (n.type === 'Literal' && typeof n.value === 'string') return /\brole\s*=|aria-live/i.test(n.value);
  if (n.type === 'TemplateLiteral') return n.expressions.length > 0 || n.quasis.some((q) => /\brole\s*=|aria-live/i.test(q.value.cooked ?? ''));
  return true;
};
const isOff = (n) => n && n.type === 'Literal' && n.value === 'off';
// a value that reads as words (a letter run): a message, a label; a dynamic key's write of one is a text write
const isWords = (n) => (n.type === 'Literal' && typeof n.value === 'string' && /[a-z]{2,}/i.test(n.value)) || (n.type === 'TemplateLiteral' && n.quasis.some((q) => /[a-z]{2,}/i.test(q.value.cooked ?? '')));
// words of a put()'s value: a words literal, a template with a letter run, or either branch of a conditional or a logical
const wordsOf = (n) => (n.type === 'ConditionalExpression' ? wordsOf(n.consequent) || wordsOf(n.alternate) : n.type === 'LogicalExpression' ? wordsOf(n.left) || wordsOf(n.right) : isWords(n));
// a CSS property write (node.style[side] = …): its values are styles, not text
const isCss = (m) => m.type === 'MemberExpression' && m.object.type === 'MemberExpression' && propName(m.object) === 'style';
// a string the call adds as text: a literal, a template, or a concatenation with one
const isText = (n) => !!n && (n.type === 'TemplateLiteral' || (n.type === 'Literal' && typeof n.value === 'string') || (n.type === 'BinaryExpression' && n.operator === '+' && (isText(n.left) || isText(n.right))) ||
  (n.type === 'CallExpression' && ((n.callee.type === 'Identifier' && n.callee.name === 'String') || (n.callee.type === 'MemberExpression' && propName(n.callee) === 'createTextNode'))));

// does a deferred callback make a message write? the ratchet's repurposing check: a text, a markup, a live role, a hidden flag, a message
// writer's call (member or bare), a role-carrying object, or a dynamic key (unknown: taken as a write)
function writesMessage(fnNode, ctx = { imported: new Set(), locals: new Map() }, depth = 0) {
  let found = false;
  const walk = (n) => {
    if (found || !n || typeof n.type !== 'string') return;
    if (n.type === 'AssignmentExpression' && n.left.type === 'MemberExpression') {
      const p = propName(n.left);
      if (p === null || TEXT_PROPS.has(p) || MARKUP_PROPS.has(p) || ROLE_PROPS.has(p) || p === 'hidden') found = true;
    }
    if (n.type === 'CallExpression') {
      const c = n.callee;
      if (c.type === 'MemberExpression' && (WRITE_CALLS.has(propName(c)) || TEXT_CALLS.has(propName(c)) || ATTR_NODE_CALLS.has(propName(c)) || /setAttribute|insertAdjacentHTML/.test(propName(c) ?? ''))) found = true;
      if (c.type === 'Identifier' && MESSAGE_FN.test(c.name)) found = true;
      // a helper the callback calls: an imported one is unknown (banned: its writes are its module's, not this record's); a module's own
      // function is resolved one level (its body is read for a write, and a helper it calls is banned there)
      if (c.type === 'Identifier' && ctx.imported.has(c.name)) found = true;
      if (c.type === 'Identifier' && ctx.locals.has(c.name)) {
        if (depth >= 1) found = true; else if (writesMessage(ctx.locals.get(c.name), ctx, depth + 1)) found = true;
      }
    }
    kids(n, walk);
  };
  walk(fnNode);
  return found;
}

export function hitsOf(src) {
  const ast = parse(src, { ecmaVersion: 'latest', sourceType: 'module', locations: true });
  const hits = [];
  const kitNs = new Set(); // namespace imports (import * as x): their members named like a kit builder are kit feedback, from any source
  const pre = (n) => {
    if (!n || typeof n.type !== 'string') return;
    if (n.type === 'ImportDeclaration') for (const s of n.specifiers) if (s.type === 'ImportNamespaceSpecifier') kitNs.add(s.local.name);
    kids(n, pre);
  };
  pre(ast);
  const handled = new Set(); // the member of a direct setAttribute(…) call (the rest are references: a hit)
  const ctx = { imported: new Set(), locals: new Map() };
  for (const st of ast.body) {
    if (st.type === 'ImportDeclaration') for (const s of st.specifiers) ctx.imported.add(s.local.name);
    if (st.type === 'FunctionDeclaration' && st.id) ctx.locals.set(st.id.name, st);
    if (st.type === 'VariableDeclaration') for (const d of st.declarations) if (d.id.type === 'Identifier' && d.init && /Function|Arrow/.test(d.init.type)) ctx.locals.set(d.id.name, d.init);
  }
  const at = (n, kind, what, extra = {}) => hits.push({ kind, line: n.loc.start.line, what, ...extra });
  const srcOf = (n) => src.slice(n.start, n.end);
  const norm = (n) => canonOf(srcOf(n)); // the value's normalized token stream: the record's pin
  const visit = (n, fn) => {
    if (!n || typeof n.type !== 'string') return;
    let f = fn;
    if (n.type === 'FunctionDeclaration' || n.type === 'FunctionExpression' || n.type === 'ArrowFunctionExpression') f = n.id?.name ?? fn;
    if (n.type === 'VariableDeclarator' && n.id.type === 'Identifier' && n.init && /Function|Arrow/.test(n.init.type)) f = n.id.name;
    if (n.type === 'Property' && !n.computed && n.key.type === 'Identifier' && n.value && /Function|Arrow/.test(n.value.type)) f = n.key.name;
    // object keys: role, aria-live, ariaLive (literal or computed); a computed key the walker cannot read takes a live value as a role
    if (n.type === 'Property') {
      const k = n.computed ? (n.key.type === 'Literal' ? String(n.key.value) : null) : nameOf(n.key);
      if (k === null && mayLive(n.value, false)) at(n, 'role', 'computed key with a live value (unknown key)');
      if (k === 'role' && mayLive(n.value)) at(n, 'role', `role: ${n.value.type === 'Literal' ? `'${n.value.value}'` : '<computed>'}`);
      if ((k === 'aria-live' || k === 'ariaLive') && !isOff(n.value)) at(n, 'aria-live', 'aria-live');
    }
    if (n.type === 'AssignmentExpression' && n.left.type === 'MemberExpression') {
      const p = propName(n.left);
      if (p === null && !isCss(n.left)) { // a dynamic key (a map's or an array's write is none of these): a words value may be a text, a live word a role
        if (isWords(n.right)) at(n, 'text-write', `${srcOf(n.left)} = (words, dynamic key)`, { fn: f, lhs: srcOf(n.left), rhs: norm(n.right) });
        if (n.right.type === 'Literal' && LIVE_ROLES.has(n.right.value)) at(n, 'role', 'dynamic key = live word');
      }
      if (p === 'role' && mayLive(n.right)) at(n, 'role', '.role = …');
      if (p !== null && LIVE_ATTRS.has(p) && p !== 'role') at(n, 'role', `.${p} = …`);
      if (n.left.object.type === 'MemberExpression' && propName(n.left.object) === 'attributes') at(n, 'role', `a write through .attributes (${srcOf(n.left)})`);
      if (p === 'ariaLive' && !isOff(n.right)) at(n, 'aria-live', '.ariaLive = …');
      if (p === 'aria-live' && !isOff(n.right)) at(n, 'aria-live', '[aria-live] = …');
      if (TEXT_PROPS.has(p)) at(n, 'text-write', `${p} =`, { fn: f, lhs: srcOf(n.left), rhs: norm(n.right) });
      if (MARKUP_PROPS.has(p) && markupLive(n.right)) at(n, 'role', `${p} with markup that may carry a live role`);
      if (MARKUP_PROPS.has(p) && !markupLive(n.right) && n.right.type === 'Literal' && /[a-z]{2,}/i.test(String(n.right.value).replace(/<[^>]*>/g, ''))) at(n, 'text-write', `${p} = literal words (no role)`, { fn: f, lhs: srcOf(n.left), rhs: norm(n.right) });
      // a destructuring target that writes a text, a role or markup: [n.textContent] = [x]
    }
    if (n.type === 'AssignmentExpression' && /Pattern$/.test(n.left.type)) for (const t of patternTargets(n.left)) {
      const p = propName(t);
      if (p === null || TEXT_PROPS.has(p)) at(n, 'text-write', `destructuring writes ${p ?? '(a dynamic key)'}`, { fn: f, lhs: srcOf(t), rhs: norm(n.right) });
      else if (ROLE_PROPS.has(p) || MARKUP_PROPS.has(p)) at(n, 'role', `destructuring writes ${p}`);
    }
    if (n.type === 'CallExpression' && n.callee.type === 'MemberExpression') {
      const c = n.callee, m = propName(c);
      if (ATTR_NODE_CALLS.has(m)) at(n, 'role', `${m}: an attribute node (its name is not read here)`);
      if (MARKUP_CALLS.has(m)) at(n, 'role', `${m}: markup that may carry a live role`);
      if (m === 'setAttribute' || m === 'setAttributeNS') {
        handled.add(c);
        const ai = m === 'setAttribute' ? 0 : 1;
        const name = n.arguments[ai]?.type === 'Literal' ? n.arguments[ai].value : null;
        if (name === null) at(n, 'role', `${m}(<computed name>, …)`);
        else if (NAME_ATTRS.has(name)) at(n, 'text-write', `${m} ${name}`, { fn: f, lhs: `${srcOf(c.object)}@${name}`, rhs: n.arguments[ai + 1] ? norm(n.arguments[ai + 1]) : '' });
        else if (LIVE_ATTRS.has(name)) at(n, name === 'aria-live' ? 'aria-live' : 'role', `${m}('${name}', …) (any value: only role.js writes a live region)`);
      }
      if (m === 'insertAdjacentHTML' && markupLive(n.arguments[1])) at(n, 'role', 'insertAdjacentHTML with markup that may carry a live role');
      // a spread of a literal array of values (…[m]) may be text: its elements are read; a spread of a call (…nodes.map(…)) is nodes
      const spreadText = (a) => a.type === 'SpreadElement' && a.argument.type === 'ArrayExpression' && a.argument.elements.some((e) => e && e.type !== 'CallExpression' && e.type !== 'NewExpression');
      if (TEXT_CALLS.has(m) && (n.arguments.some(isText) || n.arguments.some(spreadText))) at(n, 'text-write', `${m}(a message string)`, { fn: f, lhs: `${m}(…)`, rhs: n.arguments.map(norm).join(', ') });
      if (kitNs.size && c.object.type === 'Identifier' && kitNs.has(c.object.name) && KIT_FEEDBACK.has(m)) at(n, 'kit-feedback', `${c.object.name}.${m}()`);
      // Object.assign(node, { textContent }) and Object.defineProperty(node, 'role', …): the keys written, read as writes
      if (c.object.type === 'Identifier' && c.object.name === 'Object' && m === 'assign') {
        for (const a of n.arguments.slice(1)) if (a.type === 'ObjectExpression') for (const pr of a.properties) {
          const k = pr.type === 'Property' && !pr.computed ? nameOf(pr.key) : (pr.computed && pr.key.type === 'Literal' ? String(pr.key.value) : null);
          if (k === null || TEXT_PROPS.has(k) || MARKUP_PROPS.has(k) || ROLE_PROPS.has(k)) at(n, TEXT_PROPS.has(k) || k === null ? 'text-write' : 'role', `Object.assign writes ${k ?? '(a dynamic key)'}`, { fn: f, lhs: 'Object.assign', rhs: norm(pr.value ?? pr) });
        }
      }
    }
    if (n.type === 'CallExpression' && n.callee.type === 'Identifier' && n.callee.name === 'defineProperty' || (n.type === 'CallExpression' && n.callee.type === 'MemberExpression' && propName(n.callee) === 'defineProperty')) {
      const k = n.arguments[1]?.type === 'Literal' ? String(n.arguments[1].value) : null;
      if (k === null || TEXT_PROPS.has(k) || MARKUP_PROPS.has(k) || ROLE_PROPS.has(k)) at(n, k !== null && !TEXT_PROPS.has(k) ? 'role' : 'text-write', `defineProperty(${k ?? 'dynamic key'})`, { fn: f, lhs: 'defineProperty' });
    }
    // a setAttribute read as a value (Element.prototype.setAttribute.call, const set = el.setAttribute): not a direct call
    if (n.type === 'MemberExpression' && !handled.has(n) && (propName(n) === 'setAttribute' || propName(n) === 'setAttributeNS')) at(n, 'role', `${propName(n)} read as a value (not a direct call)`);
    if (n.type === 'MemberExpression' && kitNs.size && n.object.type === 'Identifier' && kitNs.has(n.object.name) && KIT_FEEDBACK.has(propName(n))) at(n, 'kit-feedback', `${n.object.name}.${propName(n)}`);
    // kit feedback builders: imported by name from any source (a re-export module too), or re-exported from a kit source
    if (n.type === 'ImportDeclaration') {
      for (const s of n.specifiers) if (s.type === 'ImportSpecifier' && KIT_FEEDBACK.has(s.imported.name)) at(s, 'kit-feedback', `import ${s.imported.name} from ${n.source.value}`);
      if (KIT_SOURCE(n.source.value) && /hwc\/ui\/status\.js$/.test(n.source.value)) at(n, 'kit-feedback', `import from ${n.source.value}`);
    }
    if (n.type === 'ExportNamedDeclaration' && n.source) {
      for (const s of n.specifiers) if (KIT_FEEDBACK.has(s.local.name) || KIT_FEEDBACK.has(s.exported.name)) at(s, 'kit-feedback', `re-export ${s.exported.name} from ${n.source.value}`);
    }
    if (n.type === 'ExportAllDeclaration') at(n, 'kit-feedback', `export * from ${n.source.value} (its names are unknown)`);
    // the kit's text setter, put(node, text): a words value is a text write (its node is the lhs); a number or a dash is a data cell
    if (n.type === 'CallExpression' && n.callee.type === 'Identifier' && n.callee.name === 'put' && n.arguments[1] && wordsOf(n.arguments[1])) at(n, 'text-write', 'put(node, words)', { fn: f, lhs: `put(${srcOf(n.arguments[0])})`, rhs: norm(n.arguments[1]) });
    // a kit el() option object: its text property (el('span', { textContent: m })) is a text write; markup in it is a role unless literal words
    if (n.type === 'CallExpression' && n.callee.type === 'Identifier' && n.callee.name === 'el') for (const a of n.arguments.slice(1)) if (a.type === 'ObjectExpression') for (const pr of a.properties) {
      const k = pr.type === 'Property' && !pr.computed ? nameOf(pr.key) : null;
      if (k !== null && TEXT_PROPS.has(k)) at(n, 'text-write', `el option ${k}`, { fn: f, lhs: `el(…).${k}`, rhs: norm(pr.value) });
      if (k !== null && MARKUP_PROPS.has(k) && markupLive(pr.value)) at(n, 'role', `el option ${k} with markup that may carry a live role`);
    }
    if (n.type === 'CallExpression') {
      const c = n.callee;
      const deferred = (c.type === 'Identifier' && DEFERRED.has(c.name)) || (c.type === 'MemberExpression' && DEFERRED.has(propName(c)));
      if (deferred && n.arguments[0] && writesMessage(n.arguments[0].type === 'Identifier' && ctx.locals.has(n.arguments[0].name) ? ctx.locals.get(n.arguments[0].name) : n.arguments[0], ctx)) at(n, 'timer-writes', 'a deferred callback that writes a message (notice show(ms) is the form)', { fn: f });
    }
    if (n.type === 'Identifier' && TIMERS.has(n.name)) at(n, 'timer', n.name, { fn: f }); // every reference: a call or a default parameter (later = setTimeout)
    if (n.type === 'MemberExpression' && !n.computed && TIMERS.has(n.property.name)) at(n, 'timer', n.property.name, { fn: f });
    // policy.after / policy.every are the page's timers now (one hit per former raw call site)
    if (n.type === 'MemberExpression' && !n.computed && n.object.type === 'Identifier' && n.object.name === 'policy' && ['after', 'every'].includes(n.property.name)) at(n, 'timer', 'policy.' + n.property.name, { fn: f });
    kids(n, (c) => visit(c, f));
  };
  visit(ast, '<module>');
  return hits;
}

// The deliberate evasions the walker does not see (documented, not hidden: the ast test asserts each one is not a hit). Each is a write the
// page can make on purpose that the reading of the code as written does not name; a review of a change that adds one is the guard.
export const OUT_OF_SCOPE = Object.freeze([
  { src: "Reflect.set(n, 'textContent', 'saved');", why: 'a deliberate evasion: the property is named by a call (Reflect.set), not a write the walker reads' },
  { src: "const { set } = Object.getOwnPropertyDescriptor(Node.prototype, 'textContent'); set.call(n, 'saved');", why: 'a deliberate evasion: a descriptor\'s setter taken and called (.set.call), not a write of the key' },
  { src: "n.classList.add('msg-saved');", why: 'no text sink: a class name carries no text, and the console\'s CSS reads no class into content (grep: no attr() or content from classes)' },
  { src: "n.dataset.msg = 'saved';", why: 'no text sink: a data-* attribute carries no text unless a stylesheet puts attr() into content, and no page stylesheet does (grep)' },
  { src: "const set = put; set(n, 'saved');", why: 'a deliberate evasion: the kit\'s text setter aliased to a new name (the call put(…) by name is caught where it is written)' },
  { src: "el('p', Object.fromEntries([['role', 'alert']]));", why: 'a deliberate evasion: the role built as pairs of an object (Object.fromEntries), not a key the walker reads' },
]);
