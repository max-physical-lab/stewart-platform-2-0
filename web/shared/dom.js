// The DOM helpers the pages share: element builders, a text write that skips no-op churn, SVG elements, a
// localStorage JSON store and a JSON fetch. Pure DOM plumbing; no state beyond the document.

// el(tag, attrs, ...children): attrs set as attributes ('class' as className, 'onX' as the listener); null children are skipped
export function el(tag, attrs = {}, ...children) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === 'class') e.className = v;
    else if (k.startsWith('on')) e.addEventListener(k.slice(2), v);
    else e.setAttribute(k, v);
  }
  e.append(...children.filter((c) => c != null));
  return e;
}

// A node's text, written only when it changes (every panel's repaint: no DOM churn while nothing moves).
export const put = (node, text) => { if (node.textContent !== text) node.textContent = text; };

// an SVG element with attributes (the SVG namespace, set once here)
const SVG = 'http://www.w3.org/2000/svg';
export const svg = (tag, attrs = {}) => {
  const e = document.createElementNS(SVG, tag);
  for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v);
  return e;
};

// localStorage with values kept as JSON. A private window or a blocked store is a miss (get: null) and a dropped write.
export const store = {
  get(key) { try { return JSON.parse(localStorage.getItem(key)); } catch { return null; } },
  set(key, value) { try { localStorage.setItem(key, JSON.stringify(value)); } catch { /* private window: forget */ } },
  remove(key) { try { localStorage.removeItem(key); } catch { /* private window: forget */ } },
};

// GET url as JSON; a non-2xx answer throws (its status in the message)
export const fetchJSON = (url) => fetch(url).then((r) => { if (!r.ok) throw new Error(`HTTP ${r.status}`); return r.json(); });
