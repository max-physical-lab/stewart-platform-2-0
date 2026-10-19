// The host's refusals of this page's commands, put where the operator who sent one
// sees them: on the card of its type (sim disturb/undisturb on the Disturb card,
// else the card that sent it), else on the Now panel. A refused mode is followed
// (the page takes the host's mode again). A refused stream is moot when this page
// is no longer in Stream (another page left it: its frame says so) or a mode was
// just refused (the first target after it): it is judged on the next frame, or
// LATE_MS on when no frame comes (paused).
export function makeRefusals({ now, move, script, catcher, returner, power, disturbs, modeAsked, bar, pause, mode }) {
  const LATE_MS = 300; // no frame comes (paused): judged anyway
  let modeRefused = -Infinity; // when the host last refused a mode (its first stream target is refused after it)
  let lateStream = null, lateTimer = 0; // a stream refusal, judged by the frame after it (or LATE_MS on)
  const judge = () => {
    clearTimeout(lateTimer);
    const r = lateStream;
    lateStream = null;
    if (r && mode() === 'stream' && performance.now() - modeRefused >= 1000) report(r);
  };
  function report(r) { // a refused command of this page: on its card by its type, else on the Now panel
    if (r.re === 'mode') modeRefused = performance.now();
    const card = r.re === 'sim' && ['disturb', 'undisturb', 'stream'].includes(r.action) ? disturbs
      : { move, script, stopScript: script, sim: catcher, power, return: returner }[r.re];
    if (card) card.failed(r.message, r.action);
    else now.alert(`${r.re ?? 'command'}: ${r.message}`);
    if (r.re === 'mode') modeAsked.clear(); // follow the host's mode again
    if (r.re === 'sim') { // by its action (the host says which; else both: they may have been)
      if (!r.action || r.action === 'timescale') bar.failedRate();
      if (!r.action || r.action === 'pause') pause.failed();
    }
  }
  return {
    // one of this page's commands, by its type; a stream's is judged on the next frame (frame)
    refused(r) {
      if (r.re !== 'stream') { report(r); return; }
      lateStream = r;
      clearTimeout(lateTimer);
      lateTimer = setTimeout(judge, LATE_MS);
    },
    frame() { if (lateStream) judge(); }, // the mode is this frame's now
    forget() { lateStream = null; }, // a new session (hello): a stream refused before it is not its business
  };
}
