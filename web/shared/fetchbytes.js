// Downloads with their bytes counted as they arrive (boot.js reports them to
// the control page's startup bar, control/loader.js). A file's total is its
// own size: X-Decoded-Length when the host sent it gzipped (host/gzipped.py:
// Content-Length counts the gzipped bytes, the reader hands them decoded),
// else Content-Length when the body is not encoded; null when neither says
// (the bytes still count, without a fraction).

export function decodedTotal(headers) {
  const decoded = headers.get('X-Decoded-Length');
  if (decoded != null) return Number(decoded);
  const enc = headers.get('Content-Encoding');
  if (enc && enc !== 'identity') return null;
  const n = headers.get('Content-Length');
  return n == null ? null : Number(n);
}

// url's body as bytes (Uint8Array), onBytes(loaded, total) as they come;
// optional: a 404 is null (total 0), not an error.
export async function fetchBytes(url, onBytes = (..._a) => {}, { optional = false, get = fetch } = {}) {
  const r = await get(url);
  if (optional && r.status === 404) { onBytes(0, 0); return null; }
  if (!r.ok) throw new Error(`${url}: HTTP ${r.status}${optional ? '' : ' (run `npm run build`?)'}`);
  const total = decodedTotal(r.headers);
  onBytes(0, total);
  // read into one buffer of the known size (a 37 MB model held once, not as chunks and their copy)
  const reader = r.body.getReader(), chunks = [];
  let n = 0, out = total ? new Uint8Array(total) : null;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    if (out && n + value.length > out.length) { chunks.push(out.subarray(0, n)); out = null; } // longer than said
    if (out) out.set(value, n); else chunks.push(value);
    n += value.length;
    onBytes(n, total);
  }
  if (out) return n === out.length ? out : out.slice(0, n);
  out = new Uint8Array(n);
  let at = 0;
  for (const c of chunks) { out.set(c, at); at += c.length; }
  return out;
}

export const parseJson = (bytes) => (bytes === null ? null : JSON.parse(new TextDecoder().decode(bytes)));

// Several downloads as one: report(loaded, total, done, waiting) over all of
// them; total stays null until every file's size is known (a sum of the known
// ones would shrink the fraction as each next one becomes known); waiting: the
// names of the files not answered yet (the host gzips model.glb on its first
// request after a restart: 1–3 s before its first byte).
export function makeTally(names, report) {
  const n = names.length;
  const loaded = new Array(n).fill(0), total = new Array(n).fill(undefined), ended = new Array(n).fill(false);
  const sum = (a) => a.reduce((s, x) => s + x, 0);
  const tell = () => report(sum(loaded), total.every((t) => t != null) ? sum(total) : null, ended.filter(Boolean).length,
    names.filter((_, i) => total[i] === undefined));
  return {
    part: (i) => (l, t) => { loaded[i] = l; total[i] = t; tell(); },
    end: (i) => { ended[i] = true; tell(); },
  };
}
