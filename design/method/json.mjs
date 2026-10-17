// JSON with ±∞ and NaN (JSON.stringify writes null for them): written as the
// strings "Infinity", "-Infinity", "NaN" (run.mjs result.json and log.jsonl;
// design/plot_method.py decode reads them back).
export const stringify = (x, indent) => JSON.stringify(x, (k, v) => (typeof v === 'number' && !Number.isFinite(v) ? String(v) : v), indent);
