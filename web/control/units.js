// The control page's units and distances (main.js).
import { UNKNOWN, sig } from 'hwc/ui/format.js';

// sig(v, n) as a number: the value the old toPrecision text read back to (the true minus read as the ASCII one). A number for the
// sites that compute with it (wheeled, sized): not finite gives NaN, which their callers never pass
export const sigValue = (v, n) => Number(sig(v, n).replace('\u2212', '-'));
// the same number as text, for a sentence or a label: the dash for a value that is not finite (never NaN or Infinity in words), else
// the number as String writes it (trailing zeros stripped, the ASCII minus)
export const sigText = (v, n) => (Number.isFinite(v) ? String(sigValue(v, n)) : UNKNOWN);

export const dist = (a, b) => Math.hypot(a[0] - b[0], a[1] - b[1], a[2] - b[2]); // mm
export const ang = (a, b) => Math.max(...[3, 4, 5].map((k) => Math.abs(a[k] - b[k]))); // deg: the largest axis off
