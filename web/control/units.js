// The control page's units and distances (main.js).
import { sig } from 'hwc/ui/format.js';

// sig(v, n) as a number: the value the old toPrecision text read back to (the true minus read as the ASCII one; not finite: NaN)
export const sigValue = (v, n) => Number(sig(v, n).replace('\u2212', '-'));

export const dist = (a, b) => Math.hypot(a[0] - b[0], a[1] - b[1], a[2] - b[2]); // mm
export const ang = (a, b) => Math.max(...[3, 4, 5].map((k) => Math.abs(a[k] - b[k]))); // deg: the largest axis off
