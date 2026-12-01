// The least DOM the control page's builders (web/control/ui.js) need, for
// node tests of a panel's logic: elements with attributes, children,
// listeners and text; no layout, no CSS. install() sets globalThis.document.
class Node {
  constructor(tag) {
    Object.assign(this, { tagName: tag.toUpperCase(), nodeType: tag === '#text' ? 3 : 1, children: [], attrs: {}, listeners: {}, className: '', id: '', value: '',
      hidden: false, _text: '', dataset: {} });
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
  // a select's selection as a browser has it: the index of the option whose value is the select's value (-1: none)
  get selectedIndex() { return this.children.findIndex((c) => c.tagName === 'OPTION' && c.value === this.value); }
  set selectedIndex(i) { const o = this.children[i]; this.value = i >= 0 && o ? o.value : ''; }
  getAttribute(k) { return k === 'class' ? (this.className || null) : (this.attrs[k] ?? null); }
  removeAttribute(k) { delete this.attrs[k]; if (k === 'class') this.className = ''; if (k === 'id') this.id = ''; }
  addEventListener(type, fn) { (this.listeners[type] ??= []).push(fn); }
  dispatch(type) { for (const fn of this.listeners[type] ?? []) fn({ type, target: this }); }
  append(...cs) { this.children.push(...cs.map((c) => (typeof c === 'string' ? text(c) : c))); }
  prepend(...cs) { this.children.unshift(...cs.map((c) => (typeof c === 'string' ? text(c) : c))); }
  replaceChildren(...cs) { this.children = []; this.append(...cs); }
  insertBefore(n, ref) { this.children = this.children.filter((c) => c !== n); const i = this.children.indexOf(ref); this.children.splice(i < 0 ? this.children.length : i, 0, n); return n; }
  get textContent() { return this._text + this.children.map((c) => c.textContent).join(''); }
  set textContent(t) { this.children = []; this._text = String(t); }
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
const text = (t) => Object.assign(new Node('#text'), { _text: t });

// parseFromString(src, 'image/svg+xml'): the root element only, read as an XML parse reads it: its tag and attributes, and
// namespaceURI from its xmlns (null without one: the null namespace, where a browser draws nothing for an SVG there)
class DOMParser {
  parseFromString(src) {
    const m = /^\s*<([\w:-]+)([^>]*)>/.exec(src);
    const root = new Node(m[1]);
    for (const [, k, v] of m[2].matchAll(/([\w:-]+)="([^"]*)"/g)) root.setAttribute(k, v);
    root.namespaceURI = root.attrs.xmlns ?? null;
    return { documentElement: root };
  }
}

export function install() {
  globalThis.document = { createElement: (tag) => new Node(tag), createElementNS: (_ns, tag) => new Node(tag), importNode: (n) => n };
  globalThis.DOMParser = DOMParser;
}
