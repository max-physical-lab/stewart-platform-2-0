// The in-page contrast sweep (run by themecheck.mjs through page.evaluate, or pasted in a console): every element that shows text, its computed
// colour against the surface actually behind it (the ancestors' backgrounds composited, the page's gradient under them), the WCAG 2.x ratio.
// Self-contained: page.evaluate serialises it, so it imports nothing. `min`: 4.5 (AA text); a label under 11 px is not large text, so none gets
// the 3:1 allowance. A disabled control (aria-disabled / :disabled) is exempt (WCAG 1.4.3: inactive components), as is text drawn in a canvas.
/** @param {{min?: number, root?: string}} [opts] root: a selector, the subtree judged (default: the page) @returns {{checked: number, bad: {path: string, text: string, fg: string, bg: string, ratio: number}[]}} */
export function sweep({ min = 4.5, root: scope = null } = {}) {
  const num = (s) => s.match(/[\d.]+/g).map(Number);
  const parse = (s) => { // rgb()/rgba(), and color(srgb r g b / a) (what a color-mix() computes to: channels 0..1)
    if (!s || s === 'transparent') return [0, 0, 0, 0];
    if (s.trim().startsWith('#')) { const h = s.trim().slice(1); return [0, 2, 4].map((i) => parseInt(h.slice(i, i + 2), 16)).concat(1); } // a custom property read as written
    const v = num(s);
    return s.startsWith('color(') ? [v[0] * 255, v[1] * 255, v[2] * 255, v[3] ?? 1] : [v[0], v[1], v[2], v[3] ?? 1];
  };
  const over = (top, under) => { const a = top[3] + under[3] * (1 - top[3]); return a === 0 ? [0, 0, 0, 0] : [0, 1, 2].map((i) => (top[i] * top[3] + under[i] * under[3] * (1 - top[3])) / a).concat(a); };
  const lin = (c) => { const x = c / 255; return x <= 0.03928 ? x / 12.92 : ((x + 0.055) / 1.055) ** 2.4; };
  const lum = (c) => 0.2126 * lin(c[0]) + 0.7152 * lin(c[1]) + 0.0722 * lin(c[2]);
  const ratio = (a, b) => { const [hi, lo] = [lum(a), lum(b)].sort((x, y) => y - x); return (hi + 0.05) / (lo + 0.05); };
  const root = getComputedStyle(document.documentElement); // (the page's custom properties)
  const page = [parse(root.getPropertyValue('--bg-center')), parse(root.getPropertyValue('--bg-edge'))]; // the gradient's two ends: the worst case is judged
  const behind = (e) => { // the surface behind e's text, composited from the nearest ancestors up; an alpha left over is laid on the page's ground
    const layers = [];
    for (let n = e; n && n.nodeType === 1; n = n.parentElement) {
      const bg = parse(getComputedStyle(n).backgroundColor);
      if (bg[3] > 0) layers.push(bg);
      if (bg[3] === 1) break;
    }
    return page.map((ground) => layers.reduceRight((under, top) => over(top, under), [...ground.slice(0, 3), 1]));
  };
  const path = (e) => { const out = []; for (let n = e; n && n !== document.body && out.length < 4; n = n.parentElement) out.push(n.tagName.toLowerCase() + (n.id ? `#${n.id}` : '') + [...n.classList].slice(0, 2).map((c) => `.${c}`).join('')); return out.join(' < '); };
  const bad = []; let checked = 0;
  const top = scope ? document.querySelector(scope) : document.body;
  for (const e of top ? [top, ...top.querySelectorAll('*')] : []) {
    const text = [...e.childNodes].filter((n) => n.nodeType === 3).map((n) => n.textContent.trim()).join(' ').trim();
    if (!text || ['SCRIPT', 'STYLE', 'CANVAS', 'SVG'].includes(e.tagName)) continue;
    const cs = getComputedStyle(e);
    const r = e.getBoundingClientRect();
    if (cs.visibility === 'hidden' || cs.display === 'none' || r.width < 1 || r.height < 1 || +cs.opacity === 0) continue;
    if (e.closest('[aria-disabled="true"], :disabled, [inert], .vh, .sr-only')) continue;
    let op = 1; for (let n = e; n && n.nodeType === 1; n = n.parentElement) op *= +getComputedStyle(n).opacity;
    if (op < 0.9) continue; // a faded element (a locked or waiting one) is the kit's dim, judged by its design, not by this ratio
    const fg = parse(cs.color);
    let worst = Infinity, which = null;
    for (const bg of behind(e)) { const seen = over(fg, bg); const q = ratio(seen, bg); if (q < worst) { worst = q; which = bg; } }
    checked += 1;
    if (worst < min) bad.push({ path: path(e), text: text.slice(0, 40), fg: cs.color, bg: `rgb(${which.slice(0, 3).map(Math.round)})`, ratio: +worst.toFixed(2) });
  }
  return { checked, bad };
}
