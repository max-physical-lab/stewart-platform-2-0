// The control kit guard (CLAUDE.md rule: web/control is built from hwc's ui kit, docs/architecture.md): an acorn AST scan of every
// web/control/**/*.js for the hand-made forms the kit replaces. The scanner is tests/control_kit_scan.mjs; the reviewed exceptions
// are tests/control_kit_allow.mjs. Here: the real page passes, the allow-list is exact (a changed line fails, a stale entry fails),
// and the scanner flags each forbidden form and the evasions of it, and passes the kit's own calls and the plain code around them.
//
// Known limits (the scanner reads literal names only): a dynamic tag, el(kind, ...) with kind a variable; spread attributes,
// el(tag, {...attrs}); a destructuring write ({title: n.title} = x) and a destructured builtin (const {toFixed} = Number.prototype);
// a key or name computed from a variable; a role, a style or a listener name held in a variable; a kit attrs object by a variable;
// innerHTML = html (markup in a variable). A reviewer reads those (scanner header lists them too).
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { readFileSync } from 'node:fs';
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
    ["b.setAttribute('aria-busy', 'true')", 'setAttribute'], ["b.removeAttribute('aria-busy')", 'setAttribute'],
    ['b.disabled = true', 'disabled write'], ["b['disabled'] = true", 'disabled write'], ['b.disabled ??= x', 'disabled write'],
    ['b.title = "x"', 'title write'], ["b['title'] = x", 'title write'], ['b[`title`] = x', 'title write'], ['b.title += x', 'title write'],
    ["Object.assign(b, {disabled: true})", 'Object.assign'], ["Object.assign(b, {title: 'x'})", 'Object.assign'],
    ["el('span', { title: 'x' })", 'attr key'],
    ["el('span', { 'aria-busy': 'true' })", 'attr key'], ["el('span', cls('a'), {title: 'x'})", 'attr key'],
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

test('[clickable] the scanner flags a hand-made click or key handler on an element, at any attribute position and as a listener', () => {
  const cases = [
    ["el('li', {role: 'x', onclick: () => pick(v)})", 'clickable'], ["make('b', {onkeydown: f})", 'clickable'],
    ["el('div', {onkeyup: f})", 'clickable'], ["el('div', {onkeypress: f})", 'clickable'], ["el('div', {ondblclick: f})", 'clickable'],
    ["el('span', cls('a'), {onclick: f}, 'x')", 'clickable'], ["el('span', opts || {onclick: f})", 'clickable'],
    ["el('span', {['onclick']: f})", 'clickable'], ["el('span', {OnClick: f})", 'clickable'],
    ['x.onclick = f', 'clickable'], ["x['onkeydown'] = f", 'clickable'], ['x.onkeyup = f', 'clickable'], ['x.onkeypress = f', 'clickable'],
    ['x.ondblclick = f', 'clickable'], ["x.addEventListener('click', f)", 'clickable'], ['x.addEventListener(`dblclick`, f)', 'clickable'],
    ["x.addEventListener('keydown', f)", 'clickable'], ["x.addEventListener('keyup', f)", 'clickable'], ["x.addEventListener('keypress', f)", 'clickable'],
  ];
  for (const [src, kind] of cases) assert.deepEqual(kinds(src), [kind], `${src}: want exactly one [${kind}]`);
});

test('[clickable] the pointer, drag, wheel, input, change, focus and blur listeners are not banned', () => {
  const fine = ["x.addEventListener('pointerdown', f)", "x.addEventListener('pointermove', f)", "x.addEventListener('wheel', f)",
    "x.addEventListener('input', f)", "x.addEventListener('change', f)", "x.addEventListener('focus', f)", "x.addEventListener('blur', f)",
    "x.addEventListener('pointerup', f)", "el('div', {onpointerdown: f})", "el('div', {onwheel: f})"];
  for (const src of fine) assert.deepEqual(kinds(src), [], src);
  assert.deepEqual(kinds("x.addEventListener(name, f)"), [], 'a listener named by a variable is a known limit');
});

test('[role] the scanner flags a control role and a tab stop on a hand-made element, in attributes and by setAttribute', () => {
  const roles = ['button', 'option', 'menuitem', 'menuitemcheckbox', 'menuitemradio', 'tab', 'switch', 'checkbox', 'radio', 'link', 'slider', 'spinbutton'];
  for (const r of roles) assert.deepEqual(kinds(`el('div', {role: '${r}'})`), ['role'], `role ${r}`);
  assert.deepEqual(kinds("el('li', {role: 'listbox'})"), [], 'a container role is not a control role');
  assert.deepEqual(kinds("el('div', {role: 'group', tabindex: 0})"), ['role'], 'tabindex is its own hit');
  assert.deepEqual(kinds("el('div', {tabindex: 0})"), ['role']);
  assert.deepEqual(kinds("el('div', {tabIndex: -1})"), ['role']);
  assert.deepEqual(kinds("b.setAttribute('role', 'option')"), ['role']);
  assert.deepEqual(kinds("b.setAttribute('tabindex', '0')"), ['role']);
  assert.deepEqual(kinds("b.setAttribute('role', 'group')"), [], 'a non-control role by setAttribute is not a hit');
  assert.deepEqual(kinds("el('div', {role: r})"), [], 'a role from a variable is a known limit');
});

test('[lock-bypass] the scanner flags aria-disabled, inert and a pointer-events none that makes a lock', () => {
  assert.deepEqual(kinds("el('div', {'aria-disabled': 'true'})"), ['lock-bypass']);
  assert.deepEqual(kinds("el('div', {inert: ''})"), ['lock-bypass']);
  assert.deepEqual(kinds("b.setAttribute('aria-disabled', 'true')"), ['lock-bypass']);
  assert.deepEqual(kinds("x.style.pointerEvents = 'none'"), ['lock-bypass']);
  assert.deepEqual(kinds("x.style['pointerEvents'] = 'none'"), ['lock-bypass']);
  assert.deepEqual(kinds("el('div', {style: 'pointer-events: none'})"), ['lock-bypass']);
  assert.deepEqual(kinds("x.style.cssText = 'pointer-events:none;'"), ['lock-bypass']);
  assert.deepEqual(kinds("x.style.setProperty('pointer-events', 'none')"), ['lock-bypass']);
  assert.deepEqual(kinds("x.style.pointerEvents = 'auto'"), [], 'a pointer-events write that is not none is not a lock');
});

test('[kit-attrs] a kit control\'s attrs object carries no disabled, title, aria-disabled, on-class, role, tabindex or handler', () => {
  const forbidden = ["disabled: true", "title: 'x'", "'aria-disabled': 'true'", "class: 'on'", "role: 'button'", "tabindex: 0", "onclick: f", "onpointerdown: f"];
  for (const call of ['button', 'toggle', 'seg', 'select', 'checkbox', 'numberField', 'slider', 'textField']) {
    for (const f of forbidden) assert.deepEqual(kinds(`${call}('x', f, {attrs: {${f}}})`), ['kit-attrs'], `${call} attrs ${f}`);
  }
  assert.deepEqual(kinds("button('x', f, {title: 'go', variant: 'quiet', attrs: {'data-x': 1}})"), [], 'the kit\'s own title option and a data attribute');
  assert.deepEqual(kinds("button('x', f, {attrs: cond ? {'data-x': 1} : {}})"), [], 'an attrs object by a variable is a known limit');
  assert.deepEqual(kinds("button('x', f, {variant: 'quiet', other: {disabled: true, role: 'button'}})"), [], 'only the attrs object is read: a forbidden key in another option is the kit\x27s own');
  assert.deepEqual(kinds("button('x', f, {attrs: {'aria-pressed': 'true', class: 'cell'}})"), []);
});

test('the name nits: a dataset title is no title write, a capital key is still a title, a clean insertAdjacentHTML is not flagged', () => {
  assert.deepEqual(kinds("b.dataset.title = 'x'"), [], 'a data-title is not a title');
  assert.deepEqual(kinds("b.dataset['title'] = 'x'"), []);
  assert.deepEqual(kinds("el('span', {Title: 'x'})"), ['attr key'], 'a capitalised key is a title');
  assert.deepEqual(kinds("el('span', {'Title': 'x'})"), ['attr key']);
  assert.deepEqual(kinds("el('span', opts || {title: 'x'})"), ['attr key'], 'the || object branch');
  assert.deepEqual(kinds("el('span', opts && {title: 'x'})"), ['attr key'], 'the && object branch');
  assert.deepEqual(kinds("row.insertAdjacentHTML('beforeend', '<span>ok</span>')"), [], 'markup with no control is clean');
});

test('the known limits are read as limits: a destructured builtin and a markup variable are not flagged', () => {
  assert.deepEqual(kinds('const {toFixed} = Number.prototype'), [], 'a destructured toFixed is a known limit');
  assert.deepEqual(kinds('x.innerHTML = html'), [], 'innerHTML from a variable is a known limit');
});

// The property and reflected-property forms of a tab stop (role), of a lock by aria-disabled or inert (lock-bypass), and of a
// Object.assign / toggleAttribute write: one case per form, each read as the attribute form's kind. A tabindex of -1 is not a tab stop.
test('[role / lock-bypass] the property forms, toggleAttribute and Object.assign are read like the attribute forms; each form is its own case', () => {
  const cases = [
    ['x.tabIndex = 0', 'role'], ['x.tabIndex = y', 'role'], ["x.role = 'button'", 'role'], ["x.ariaRole = 'option'", 'role'],
    ['x.ariaDisabled = "true"', 'lock-bypass'], ['x.inert = closed', 'lock-bypass'],
    ["Object.assign(n, {tabIndex: 0})", 'role'], ["Object.assign(n, {role: 'menuitem'})", 'role'],
    ["Object.assign(n, {inert: true})", 'lock-bypass'], ["Object.assign(n, {ariaDisabled: 'true'})", 'lock-bypass'],
    ["n.toggleAttribute('inert', on)", 'lock-bypass'], ["n.toggleAttribute('aria-disabled', on)", 'lock-bypass'],
    ["n.toggleAttribute('tabindex', on)", 'role'], ["n.toggleAttribute('disabled', on)", 'setAttribute'],
  ];
  for (const [src, kind] of cases) assert.deepEqual(kinds(src), [kind], `${src} is a ${kind} hit`);
});

test('[role] a tabindex of -1 in a kit control attrs is not a tab stop (the row leaves the tab order); a hand-made node keeps every tabindex a hit', () => {
  assert.deepEqual(kinds("button('x', f, {attrs: {tabindex: -1}})"), [], 'a kit button out of the tab order passes');
  assert.deepEqual(kinds("button('x', f, {attrs: {tabIndex: -1, class: 'pal-row'}})"), [], 'the key in any case');
  assert.deepEqual(kinds("button('x', f, {attrs: {tabindex: 0}})"), ['kit-attrs'], 'a tab stop in a kit attrs is still a hit');
  for (const call of ['slider', 'seg', 'numberField', 'toggle']) {
    assert.deepEqual(kinds(`${call}('x', f, {attrs: {tabindex: -1}})`), ['kit-attrs'], `${call} out of the tab order is a real control removed from the tab order`);
  }
  assert.deepEqual(kinds("button('x', f, {attrs: {tabindex: '0'}})"), ['kit-attrs'], 'a string 0 on a button is a tab stop');
  assert.deepEqual(kinds("el('li', {tabindex: -1})"), ['role'], 'a hand-made node: any tabindex is a hit');
  assert.deepEqual(kinds('x.tabIndex = -1'), ['role'], 'the property form too');
  assert.deepEqual(kinds("n.setAttribute('tabindex', '-1')"), ['role']);
});

test('docs/architecture.md names the allow-list size the file has (the guard table row; the count is read, not kept by hand)', () => {
  const doc = readFileSync(new URL('../docs/architecture.md', import.meta.url), 'utf8');
  const m = doc.match(/`control_kit_allow\.mjs` 的 `ALLOW`（(\d+) 項/);
  assert.ok(m, 'the guard table names the count of control_kit_allow.mjs ALLOW');
  assert.equal(Number(m[1]), Object.values(ALLOW).reduce((n, v) => n + v.length, 0), 'the doc count is the file\'s entries');
});
