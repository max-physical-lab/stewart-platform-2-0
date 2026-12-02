// ModeController (Phase 5): the mode the page shows (the store's `mode`) and what changing it does to the windows. One owner
// of the mode's side effects: main.js calls set / rebuilt / follow, nothing else sets the mode. No DOM: the windows are the
// injected `fx` (each call is one window's; main.js binds them).
//
// STATE DIAGRAM (the mode's: state × event → effects; tests/control_mode_controller.test.mjs holds each row)
//   states: null (no hello yet) · idle · stream · move · balance · script … (the host's modes, hello.modes)
//   slider modes: stream, move (the target is the sliders'); other modes: the host's target is the ghost.
//   events:
//     set(m, send=true)   the page chose m (send: tell the host)      m === current: nothing
//     follow(m)           a frame shows the host's mode m (no send)   as set(m, false), when m differs and is a mode
//     hello(want)         a new session: the host's mode, set again  as set(want, false) after the current is cleared (null)
//     rebuilt()           the host's machine was built anew          stream: a page that leads retells its target, else adopts
//   a slider mode entered: the sliders on the target (redraw), the hint, streaming on for stream, the adoption armed;
//   a non-slider mode: idle (the ghost is the host's), streaming off, the adoption dropped.
//   the leases: a lost lease changes nothing here (the gate re-locks: state/pageState.js lease).

export const isSlider = (m) => m === 'stream' || m === 'move'; // the target is the sliders'

/**
 * @param {{ store: { get: () => any, setMode: (m: any) => void }, fx: Record<string, (...a: any[]) => any> }} o
 * fx: pick(m) its template; collision(on); moveShow(on); catcherShow(on); nowReset(); moveCancel(); scriptCancel(); inspectClear();
 * sendMode(m); hint(m); redraw(); streaming(on); adoptEnter(m); idle(); adoptDrop(); leads(); retell()
 */
export function createModeController({ store, fx }) {
  const mode = () => store.get().mode;
  // m chosen (send: the host is told: fx.sendMode, whose wait the inflight store holds) or shown (follow, hello: no send)
  function set(m, send = true) {
    if (m === mode()) return;
    store.setMode(m);
    const slider = isSlider(m);
    fx.pick(m); // its template: six axes (Stream, Move), the menu (Script), Auto's words, Hold's
    fx.collision(slider);
    fx.moveShow(m === 'move');
    fx.catcherShow(m === 'balance');
    fx.nowReset();
    fx.moveCancel();
    fx.scriptCancel();
    if (!slider) fx.inspectClear(); // no target of the user's to check: the heat map goes
    if (send) fx.sendMode(m);
    if (slider) {
      fx.hint(m);
      fx.redraw(); // the target on the ghost and the sliders, its walls asked
      fx.streaming(m === 'stream');
      fx.adoptEnter(m); // the host's target, from its first frame in m: nothing sent
    } else {
      fx.idle(); // the ghost is the host's target (frames): no slider question drawn over it
      fx.streaming(false);
      fx.adoptDrop();
    }
  }
  return {
    mode,
    set,
    /** a frame shows the host's mode m: taken when it is a mode the page knows (modes) and is not the one shown */
    follow(m, known) { if (known && m !== mode()) { set(m, false); return true; } return false; },
    /** the host's machine was built anew: in Stream a page that leads tells its target again; one that does not adopts the host's */
    rebuilt() {
      if (mode() !== 'stream') return;
      if (fx.leads()) fx.retell(); else fx.adoptEnter(mode());
    },
  };
}
