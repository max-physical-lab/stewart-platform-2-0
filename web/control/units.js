// The control page's units and distances (main.js).
export const RPM = 60 / (2 * Math.PI);
export const dist = (a, b) => Math.hypot(a[0] - b[0], a[1] - b[1], a[2] - b[2]); // mm
export const ang = (a, b) => Math.max(...[3, 4, 5].map((k) => Math.abs(a[k] - b[k]))); // deg: the largest axis off
