// The smoke's power step, decided from the page's own controls (the gate's output: a control is enabled when its state allows it). Runs
// inside the page (smoke.mjs passes it to waitForFunction), so it reads only the DOM and returns: 'on' when Script is already enabled (the
// machine is on: nothing to enable), 'enable' when Enable is (a cold machine), null while neither is (the host's readiness has not reached
// the page yet). Self-contained: it is serialized into the page.
export function powerStepInPage() {
  const script = document.querySelector('[data-mode="script"]');
  if (script && script.getAttribute('aria-disabled') !== 'true') return 'on';
  const enable = document.querySelector('button[data-verb="power.enable"]');
  if (enable && enable.getAttribute('aria-disabled') !== 'true') return 'enable';
  return null;
}
