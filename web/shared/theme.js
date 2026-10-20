// The light / dark setting of a page (look/tokens.css: <html data-theme>). The
// control page (control/bar.js) and the replay page keep it under one key in
// this browser, so a choice made on either holds on the other when it loads
// and, through the storage event, while both are open. Pinned only while it
// differs from the system's (as bar.js does); none: the system's look. Without
// storage (a private window, blocked site data) the choice is this page's.
export const KEY = 'stewart-control-theme';
const SYSTEM = '(prefers-color-scheme: dark)';

const prefersDark = () => !!globalThis.matchMedia?.(SYSTEM).matches;
function read() {
  try { const v = globalThis.localStorage.getItem(KEY); return v === 'dark' || v === 'light' ? v : null; } catch { return null; }
}
function write(v) {
  try { if (v) globalThis.localStorage.setItem(KEY, v); else globalThis.localStorage.removeItem(KEY); } catch { /* private window: forget */ }
}
// the pin shown on the page: data-theme while it differs from the system's, else none
function apply(pin) {
  const root = document.documentElement;
  if (pin !== null && (pin === 'dark') !== prefersDark()) root.dataset.theme = pin;
  else delete root.dataset.theme;
}

// Applies the stored choice and follows the system and other pages. onChange()
// runs once now, when the look is applied, and after each later change: the
// caller repaints its own controls, so none is left showing the wrong state.
export function initTheme(onChange = () => {}) {
  const pin = read();
  apply(pin);
  if (pin !== null && (pin === 'dark') === prefersDark()) write(null); // a pin equal to the system's look: follow it
  globalThis.matchMedia?.(SYSTEM).addEventListener?.('change', () => onChange());
  globalThis.addEventListener?.('storage', (e) => {
    if (e.key !== KEY) return;
    apply(read());
    onChange();
  });
  onChange();
}

// The look in effect: 'light' | 'dark'.
export function getTheme() {
  const pinned = document.documentElement.dataset.theme;
  return pinned === 'dark' || pinned === 'light' ? pinned : prefersDark() ? 'dark' : 'light';
}

// mode 'light' | 'dark' pins that look; null (or the system's look) follows the system.
export function setTheme(mode) {
  const pin = mode === 'light' || mode === 'dark' ? mode : null;
  apply(pin);
  write(pin !== null && (pin === 'dark') !== prefersDark() ? pin : null);
}
