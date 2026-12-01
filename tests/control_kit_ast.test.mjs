// The control kit guard (CLAUDE.md rule: web/control is built from hwc's ui kit, docs/architecture.md): an acorn AST scan of every
// web/control/**/*.js for the hand-made forms the kit replaces. The scanner is tests/control_kit_scan.mjs; the reviewed exceptions
// are tests/control_kit_allow.mjs. Here: the real page passes, the allow-list is exact (a changed line fails, a stale entry fails),
// and the scanner flags each forbidden form and the evasions of it, and passes the kit's own calls and the plain code around them.
//
// Known limits (the scanner reads literal names only): a dynamic tag, el(kind, ...) with kind a variable; spread attributes,
// el(tag, {...attrs}); a destructuring write ({title: n.title} = x); a key or name computed from a variable. A reviewer reads those.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { ALLOW } from './control_kit_allow.mjs';
import { EXCEPTION_KINDS, controlSources, judge, scanSource } from './control_kit_scan.mjs';

const at = (src) => scanSource('web/control/x.js', src);
const kinds = (src) => at(src).map((h) => h.kind);

test('the real control page parses and every hit is allow-listed, and every allow-list entry is still a hit', () => {
  const sources = controlSources();
  assert.ok(sources.size > 40, `the scan reads the control page (${sources.size} files)`);
  assert.ok(sources.has('web/control/panels/drives.js'), 'the scan reaches panels/ (a non-recursive read would not)');
  const { violations, stale } = judge(sources, ALLOW);
  assert.deepEqual(violations, [], 'build the control page with the ui kit (a new hit, or a changed allow-listed line)');
  assert.deepEqual(stale, [], 'a stale allow-list entry: drop it (its line changed or is gone)');
});

test('the allow-list holds only the exceptions a kit control cannot take, each with a real reason', () => {
  for (const [file, entries] of Object.entries(ALLOW)) {
    for (const e of entries) {
      assert.ok(EXCEPTION_KINDS.includes(e.kind), `${file}: [${e.kind}] is no exception kind (${EXCEPTION_KINDS.join(', ')})`);
      assert.ok(e.text.length > 0, `${file}: an entry names its source text`);
      assert.ok(e.why.trim().length >= 40, `${file}: [${e.kind}] needs a real reason (40+ characters): ${e.text.slice(0, 60)}`);
    }
  }
});

test('the scanner flags each forbidden form under its kind', () => {
  const cases = [
    ["el('button', {}, 'Go')", 'button'], ['make("button", {})', 'button'], ['el(`button`, {})', 'button'], ["el('Button')", 'button'],
    ["el('input', {type: 'text'})", 'input'], ["el('select')", 'select'], ["el('textarea')", 'textarea'],
    ['document.createElement("div")', 'createElement'], ["document['createElement']('div')", 'createElement'],
    ["document.createElementNS(ns, 'g')", 'createElement'],
    ["x.innerHTML = '<button>Go</button>'", 'innerHTML'], ['x.innerHTML += `<input type="range">`', 'innerHTML'],
    ["x.outerHTML = '<SELECT></SELECT>'", 'innerHTML'],
    ["row.insertAdjacentHTML('beforeend', '<BUTTON>x</BUTTON>')", 'insertAdjacentHTML'],
    ['row.insertAdjacentHTML("beforeend", `<textarea>`)', 'insertAdjacentHTML'],
    ['x.toFixed(2)', 'toFixed'], ['const f = Number.prototype.toFixed', 'toFixed'], ['x.toPrecision(3)', 'toPrecision'],
    ['n.toLocaleString()', 'number format'], ["new Intl.NumberFormat('en').format(v)", 'number format'],
    ["const o = new Option('a', 'a')", 'new Option'],
    ["n.classList.toggle('on', v)", 'on-class'], ["n.classList.add('on')", 'on-class'], ["n.classList.replace('x', 'on')", 'on-class'],
    ["n.classList.remove('on')", 'on-class'], ["n['classList'].add('on')", 'on-class'],
    ["x.className = 'on'", 'on-class'], ["x.className += ' on'", 'on-class'], ['x.className = `a ${b} on`', 'on-class'],
    ["x.className = cond ? 'a' : 'on'", 'on-class'],
    ["el('div', {class: 'on'})", 'on-class'], ["make('span', {class: 'a on'})", 'on-class'],
    ["b.setAttribute('disabled', '')", 'setAttribute'], ['b.setAttribute(`title`, "x")', 'setAttribute'],
    ["b.removeAttribute('title')", 'setAttribute'], ["b.setAttribute('class', 'on')", 'on-class'],
    ['b.disabled = true', 'disabled write'], ["b['disabled'] = true", 'disabled write'], ['b.disabled ??= x', 'disabled write'],
    ['b.title = "x"', 'title write'], ["b['title'] = x", 'title write'], ['b[`title`] = x', 'title write'], ['b.title += x', 'title write'],
    ["Object.assign(b, {disabled: true})", 'Object.assign'], ["Object.assign(b, {title: 'x'})", 'Object.assign'],
    ["el('span', { title: 'x' })", 'attr key'], ["el('span', cls('a'), {title: 'x'})", 'attr key'],
    ["el('span', {['title']: x})", 'attr key'], ["el('span', {'title': 'x'})", 'attr key'], ["el('span', {disabled: true})", 'attr key'],
    ["el('div', cond ? {title: 'x'} : {})", 'attr key'], ["make('span', {'disabled': true}, 'x')", 'attr key'],
    ['el("i", { class: d, title: `L${i}` })', 'attr key'],
  ];
  for (const [src, kind] of cases) assert.deepEqual(kinds(src), [kind], `${src}: want exactly one [${kind}]`);
});

test('the scanner sees the evasions the review named, on the same line as a regex literal or behind a comma or a key form', () => {
  assert.deepEqual(kinds("const ok = /^https?:\\/\\//.test(s); el('button', {});"), ['button'], 'a regex literal before el(button)');
  assert.deepEqual(kinds("b['title'] = x;"), ['title write']);
  assert.deepEqual(kinds('b.title += x;'), ['title write']);
  assert.deepEqual(kinds('b.disabled ??= x;'), ['disabled write']);
  assert.deepEqual(kinds("el('span', cls('a'), {title: 'x'});"), ['attr key'], 'the attributes at the third argument');
  assert.deepEqual(kinds('el("span", {[`title`]: x});'), ['attr key'], 'a computed key from a template literal');
  assert.deepEqual(kinds("Object.assign(b, {disabled: true});"), ['Object.assign']);
  assert.deepEqual(kinds('b.setAttribute(`title`, x);'), ['setAttribute']);
  assert.deepEqual(kinds("row.insertAdjacentHTML('beforeend', '<BUTTON>');"), ['insertAdjacentHTML']);
  assert.deepEqual(kinds("x.className = 'on';"), ['on-class'], 'a className assignment');
  assert.deepEqual(kinds("el('div', {class: 'on'});"), ['on-class']);
  assert.deepEqual(kinds("x.classList.add('On')"), ['on-class'], 'the class token in any case');
  assert.deepEqual(kinds("el('textarea');"), ['textarea']);
  assert.deepEqual(kinds("el('span', {title: 'a'}); el('span', {title: 'b'});"), ['attr key', 'attr key'], 'two calls on one line: two hits');
});

test('the scanner passes the kit\'s own calls, text in strings and comments, reads and the plain code around them', () => {
  const clean = [
    "// el('button', {}, 'x') and x.toFixed(2) and document.createElement('div')",
    "/* b.title = 'x'; el('span', {title: 'x'}) */",
    "const s = 'toFixed', t = 'createElement', u = 'x.title = 1', v = '<button>';",
    "const b = button('Go', onGo, {title: 'go', variant: 'quiet'}); toggle({title: 'x'}); num(v, 2); sig(v, 3);",
    "lockNode(b, 'why'); retitle(b, 'x'); seg({options: [{id: 'a', title: 'a'}]});",
    "if (a.disabled == true) {} const t = b.title; const d = b.disabled;",
    "el('span', {class: 'cell', 'data-title': 'x'}); el('div', {class: cls('cell', on ? 'x' : 'y')}, 'title');",
    "x.classList.toggle('open', mode === 'on'); x.classList.add('open');",
    "b.setAttribute('aria-pressed', 'true'); b.setAttribute('data-x', 'y'); x.innerHTML = ''; x.innerHTML = '<span>ok</span>';",
    "const o = { disabled: true, title: 'x' }; Object.assign(b, {'data-x': 1}); x.className = 'cell';",
    'const f = (o) => o.toFixedDigits(2); const g = o.toLocaleStringy;',
  ];
  for (const src of clean) assert.deepEqual(at(src), [], src);
});

test('a flagged hit carries its file, line, kind and the kit replacement it names', () => {
  const [h] = at("const a = 1;\nel('button', {}, 'Go');");
  assert.equal(h.line, 2);
  assert.equal(h.kind, 'button');
  assert.match(h.fix, /button\(label, onClick/, 'the button hint names the kit call');
  assert.ok(at("el('input')")[0].fix.includes('ui.js'), 'every hint names ui.js');
});

test('the allow-list is exact: a changed line fails, a second identical hit needs a second entry, a stale entry fails', () => {
  const one = new Map([['web/control/x.js', "b.title = 'y';\n"]]);
  const entry = { kind: 'title write', text: "b.title = 'y'", why: 'a text node whose title is its own sentence (40+ characters here).' };
  assert.deepEqual(judge(one, { 'web/control/x.js': [entry] }), { violations: [], stale: [] });
  const changed = new Map([['web/control/x.js', "b.title = 'z';\n"]]);
  const r = judge(changed, { 'web/control/x.js': [entry] });
  assert.equal(r.violations.length, 1, 'a changed line is a new hit');
  assert.equal(r.stale.length, 1, 'and its entry is now stale');
  const twice = new Map([['web/control/x.js', "b.title = 'y';\nb.title = 'y';\n"]]);
  assert.equal(judge(twice, { 'web/control/x.js': [entry] }).violations.length, 1, 'a second identical line is not covered by one entry');
  assert.equal(judge(one, { 'web/control/y.js': [entry] }).violations.length, 1, 'an entry names its file');
  assert.equal(judge(one, { 'web/control/x.js': [{ ...entry, kind: 'attr key' }] }).violations.length, 1, 'an entry names its kind');
  assert.equal(judge(new Map(), { 'web/control/gone.js': [entry] }).stale.length, 1, 'an entry for a file that is gone is stale');
});

test('a hit is its offending node: the whole call for a call, the property for an attribute, the parse error for a module that does not parse', () => {
  const [call] = at("x.toFixed(2);");
  assert.equal(call.text, 'x.toFixed(2)', 'a callee member is reported with its call');
  const [prop] = at("el('span', {title: cellName(f, i)});");
  assert.equal(prop.text, 'title: cellName(f, i)', 'an attribute is its property');
  assert.equal(at("const = ;")[0].kind, 'parse', 'a module that does not parse is a hit, never a pass');
});
