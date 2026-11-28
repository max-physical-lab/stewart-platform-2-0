// The least DOM the control page's builders (web/control/ui.js) need, for
// node tests of a panel's logic: elements with attributes, children,
// listeners and text; no layout, no CSS. install() sets globalThis.document.
class Node {
  constructor(tag) {
    Object.assign(this, { tagName: tag.toUpperCase(), children: [], attrs: {}, listeners: {}, className: '', value: '',
      title: '', hidden: false, _text: '', dataset: {} });
    this.style = { setProperty(k, v) { this[k] = v; }, removeProperty(k) { delete this[k]; } }; // custom properties too
  }
  setAttribute(k, v) { this.attrs[k] = String(v); if (k === 'value') this.value = String(v); if (k === 'hidden') this.hidden = true; }
  getAttribute(k) { return this.attrs[k] ?? null; }
  removeAttribute(k) { delete this.attrs[k]; }
  addEventListener(type, fn) { (this.listeners[type] ??= []).push(fn); }
  dispatch(type) { for (const fn of this.listeners[type] ?? []) fn({ type, target: this }); }
  append(...cs) { this.children.push(...cs.map((c) => (typeof c === 'string' ? text(c) : c))); }
  prepend(...cs) { this.children.unshift(...cs.map((c) => (typeof c === 'string' ? text(c) : c))); }
  replaceChildren(...cs) { this.children = []; this.append(...cs); }
  insertBefore(n, ref) { this.children = this.children.filter((c) => c !== n); const i = this.children.indexOf(ref); this.children.splice(i < 0 ? this.children.length : i, 0, n); return n; }
  get textContent() { return this._text + this.children.map((c) => c.textContent).join(''); }
  set textContent(t) { this.children = []; this._text = String(t); }
  get classList() { const n = this; return { toggle: () => {}, add: () => {}, remove: () => {}, contains: (c) => n.className.split(' ').includes(c) }; }
  *all() { for (const c of this.children) { if (c instanceof Node) { yield c; yield* c.all(); } } }
  querySelector(tag) { for (const n of this.all()) if (n.tagName === tag.toUpperCase()) return n; return null; }
  querySelectorAll(tag) { return [...this.all()].filter((n) => n.tagName === tag.toUpperCase()); }
}
const text = (t) => Object.assign(new Node('#text'), { _text: t });

export function install() {
  globalThis.document = { createElement: (tag) => new Node(tag) };
}
