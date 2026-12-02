// The least DOM the control page's builders (web/control/ui.js) need, for
// node tests of a panel's logic: elements with attributes, children,
// listeners and text; no layout, no CSS. install() sets globalThis.document.
// every event type a listener is registered for, in order (document, elements and window; control_window_env.mjs): the snapshot pins the set
export const LISTENED = [];

class Node {
  constructor(tag) {
    Object.assign(this, { tagName: tag.toUpperCase(), nodeType: tag === '#text' ? 3 : 1, children: [], attrs: {}, listeners: {}, className: '',
      id: '', hidden: false, _text: '', dataset: {} });
    this._v = ''; // the value as set; a select's is its selected option's (value below), so no value is set in the literal above
    // title reflects the attribute, as in a DOM: a lock's own title is read and restored through getAttribute / removeAttribute
    Object.defineProperty(this, 'title', { get() { return this.attrs.title ?? ''; }, set(v) { if (v == null) delete this.attrs.title; else this.attrs.title = String(v); }, enumerable: true, configurable: true });
    this.style = { setProperty(k, v) { this[k] = v; }, removeProperty(k) { delete this[k]; } }; // custom properties too
  }
  // class and id are the properties a DOM reflects: setAttribute('class') is className, as in a browser
  setAttribute(k, v) {
    this.attrs[k] = String(v);
    if (k === 'class') this.className = String(v);
    if (k === 'id') this.id = String(v);
    if (k === 'value') this.value = String(v);
    if (k === 'hidden') this.hidden = true;
  }
  // value as a browser keeps it. A range's value is sanitized on read (clamped to [min, max], snapped to step when step is a number;
  // an invalid one is the midpoint). A select's is its selected option's value, '' with none. The selection is an option node:
  // none picked (selectedIndex -1) is an explicit null, the first option once the picked one is gone, and the first option
  // when nothing was picked (a fresh select with options is at 0).
  get value() {
    if (this.tagName === 'SELECT') { const i = this.selectedIndex; return i >= 0 ? this.children[i].value : ''; }
    if (this.attrs.type === 'range') return String(rangeValue(this, this._v));
    return this._v;
  }
  set value(v) {
    if (this.tagName === 'SELECT') { this._sel = this.children.find((c) => c.tagName === 'OPTION' && c.value === String(v)) ?? null; return; }
    this._v = v == null ? '' : String(v);
  }
  get selectedIndex() {
    if (this.tagName !== 'SELECT') return -1;
    if (this._sel === undefined && !this.children.length) return -1; // a fresh select: the first option once it has one
    if (this._sel === undefined || (this._sel && !this.children.includes(this._sel))) this._sel = this.children[0] ?? null;
    return this._sel ? this.children.indexOf(this._sel) : -1;
  }
  set selectedIndex(i) { this._sel = i >= 0 ? this.children[i] ?? null : null; }
  getAttribute(k) { return k === 'class' ? (this.className || null) : (this.attrs[k] ?? null); }
  hasAttribute(k) { return Object.hasOwn(this.attrs, k); }
  removeAttribute(k) { delete this.attrs[k]; if (k === 'class') this.className = ''; if (k === 'id') this.id = ''; if (k === 'hidden') this.hidden = false; }
  // focus: the one focused node (document.activeElement), as a browser keeps it. A browser focuses no node that is hidden (it or an
  // ancestor has the hidden attribute) nor a natively disabled one; an aria-disabled button stays focusable (lock.js)
  focus() {
    if (this.disabled === true) return;
    for (let n = this; n; n = n.parentNode) if (n.hidden) return;
    globalThis.document.activeElement = this;
  }
  addEventListener(type, fn) { LISTENED.push(type); (this.listeners[type] ??= []).push(fn); }
  dispatch(type) { for (const fn of this.listeners[type] ?? []) fn({ type, target: this }); }
  // a node moves: appended, it leaves its old parent (parentNode, as in a browser); a fragment's children move in, the fragment empty
  _take(cs) {
    return cs.flatMap((c) => {
      if (typeof c === 'string') return [text(c)];
      if (c.nodeType === 11) { const moved = c.children.splice(0); moved.forEach((m) => { m.parentNode = null; }); return moved; }
      return [c];
    });
  }
  _place(ks) { for (const k of ks) { k.parentNode?._drop(k); k.parentNode = this; } }
  _drop(c) { this._blur(c); this.children = this.children.filter((x) => x !== c); if (c.parentNode === this) c.parentNode = null; }
  // a node leaving the page takes the focus with it when it holds it or a node below it: the focus is then the body's, as in a browser
  _blur(c) { const d = globalThis.document; if (d?.activeElement && c.contains(d.activeElement)) d.activeElement = d.body ?? null; }
  remove() { this.parentNode?._drop(this); }
  removeChild(c) { if (c.parentNode !== this) throw new Error('NotFoundError: removeChild: the node is not a child of this node'); this._drop(c); return c; }
  append(...cs) { const ks = this._take(cs); this._place(ks); this.children.push(...ks); this._inserted(); }
  prepend(...cs) { const ks = this._take(cs); this._place(ks); this.children.unshift(...ks); this._inserted(); }
  // as a browser: the node is replaced by the nodes (none removes it); a node not in a parent does nothing
  replaceWith(...cs) { const p = this.parentNode; if (!p) return; const i = p.children.indexOf(this); const ks = this._take(cs); p._drop(this); p._place(ks); p.children.splice(i, 0, ...ks); p._inserted(); }
  get ownerDocument() { return globalThis.document; }
  replaceChildren(...cs) { for (const c of this.children) { this._blur(c); c.parentNode = null; } this.children = []; this.append(...cs); }
  // a fragment moves all its children, in order, before ref (ref null: appended). A ref that is not a child throws, as a browser's
  // NotFoundError does, before anything moves
  insertBefore(n, ref) {
    if (ref != null && !this.children.includes(ref)) throw new Error('NotFoundError: insertBefore: the reference node is not a child of this node');
    const ks = this._take([n]); this._place(ks); this.children = this.children.filter((c) => !ks.includes(c));
    const i = ref == null ? -1 : this.children.indexOf(ref);
    this.children.splice(i < 0 ? this.children.length : i, 0, ...ks); this._inserted(); return n;
  }
  // a node is connected when its root is the document body (the page the kit writes its reason nodes into)
  get isConnected() { let n = this; while (n.parentNode) n = n.parentNode; return n === globalThis.document?.body; }
  // true for the node itself and any node below it
  contains(other) { for (let n = other; n; n = n.parentNode) if (n === this) return true; return false; }
  // a browser runs the selectedness algorithm when options are inserted: a select with options and none selected (after value = an
  // unlisted one, or selectedIndex = -1) selects its first option; a selected option stays selected
  _inserted() {
    if (this.tagName === 'SELECT' && this.children.length && (this._sel == null || !this.children.includes(this._sel))) this._sel = this.children[0];
  }
  // the child list as a browser reads it (the kit table reads them: a cell that holds nodes is not set over)
  get childNodes() { return this.children; }
  get firstChild() { return this.children[0] ?? null; }
  get nextSibling() { const p = this.parentNode; if (!p) return null; return p.children[p.children.indexOf(this) + 1] ?? null; }
  get lastChild() { return this.children.at(-1) ?? null; }
  get textContent() { return this._text + this.children.map((c) => c.textContent).join(''); }
  // as a browser: the text becomes one text child node (none for ''), so childNodes and firstChild see it
  // null (and undefined, a nullable DOMString) is the empty string, as in a browser: no text node at all
  set textContent(t) { for (const c of this.children) { this._blur(c); c.parentNode = null; } this.children = []; if (t != null && t !== '') this.append(text(String(t))); }
  // classList over className (the one state): add, remove, toggle(name, force) and contains keep className in sync
  get classList() {
    const n = this;
    const names = () => n.className.split(/\s+/).filter(Boolean);
    const set = (list) => { n.className = list.join(' '); };
    return {
      add: (...cs) => set([...new Set([...names(), ...cs])]),
      remove: (...cs) => set(names().filter((c) => !cs.includes(c))),
      toggle(c, force) {
        const on = names().includes(c), want = force ?? !on;
        if (want && !on) set([...names(), c]);
        else if (!want && on) set(names().filter((x) => x !== c));
        return want;
      },
      contains: (c) => names().includes(c),
    };
  }
  *all() { for (const c of this.children) { if (c instanceof Node) { yield c; yield* c.all(); } } }
  querySelector(tag) { for (const n of this.all()) if (n.tagName === tag.toUpperCase()) return n; return null; }
  querySelectorAll(tag) { return [...this.all()].filter((n) => n.tagName === tag.toUpperCase()); }
}
const text = (t) => { const n = new Node('#text'); n._text = t; // a text node has nodeValue (a browser property busy.js reads)
  Object.defineProperty(n, 'nodeValue', { get() { return this._text; }, set(v) { this._text = String(v); } }); return n; };

// a number attribute as a browser reads it: the default when absent or not a number
const num = (a, d) => (a == null || !Number.isFinite(+a) ? d : +a);
// the range's value as a browser sanitizes it: a number (an invalid one is the midpoint), clamped to [min, max] (default 0 and 100),
// snapped to the nearest step from min (step 'any' is none; absent is 1)
function rangeValue(n, raw) {
  const min = num(n.attrs.min, 0), max = num(n.attrs.max, 100);
  const st = n.attrs.step === 'any' ? null : num(n.attrs.step, 1) > 0 ? num(n.attrs.step, 1) : 1;
  let v = raw === '' || !Number.isFinite(+raw) ? min + (max - min) / 2 : +raw;
  const clamp = (x) => Math.min(max, Math.max(min, x));
  v = clamp(v);
  if (st != null) v = clamp(Number((min + Math.round((v - min) / st) * st).toFixed(10)));
  return v;
}

// parseFromString(src, 'image/svg+xml'): the root element only, read as an XML parse reads it: its tag and attributes, and
// namespaceURI from its xmlns (null without one: the null namespace, where a browser draws nothing for an SVG there)
class DOMParser {
  parseFromString(src) {
    const m = /^\s*<([\w:-]+)([^>]*)>/.exec(src);
    const root = new Node(m[1]);
    for (const [, k, v] of m[2].matchAll(/([\w:-]+)="([^"]*)"/g)) root.setAttribute(k, v);
    root.namespaceURI = root.attrs.xmlns ?? null;
    Object.assign(root, { localName: m[1], getElementsByTagName: () => [], attributes: Object.entries(root.attrs).map(([name, value]) => ({ name, value })) });
    return { documentElement: root, getElementsByTagName: () => [] }; // no parse error in this stub, and no child elements
  }
}

export function install() {
  const body = new Node('body');
  globalThis.document = { body, activeElement: null, addEventListener: (type) => LISTENED.push(type), removeEventListener() {}, createElement: (tag) => new Node(tag), createTextNode: (t) => text(t), createElementNS: (_ns, tag) => new Node(tag), importNode: (n) => n,
    createDocumentFragment: () => Object.assign(new Node('#document-fragment'), { nodeType: 11 }) };
  globalThis.DOMParser = DOMParser;
}
