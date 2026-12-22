// ModeController (Phase 5): the mode the page shows (the store's `mode`) and what changing it does to the windows. One owner
// of the mode's side effects: web/control/page.js calls set / hello / rebuilt / follow, and store.setMode is called here and nowhere else.
// No DOM: the windows are the injected `fx` (each call is one window's; web/control/page.js binds them).
//
// STATE DIAGRAM (the mode's: state × event → effects; tests/control_mode_controller.test.mjs holds each row)
//   states: null (no hello yet) · idle · stream · move · balance · script … (the host's modes, hello.modes)
//   slider modes: stream, move (the target is the sliders'); other modes: the host's target is the ghost.
//   events:
//     set(m, send=true)   the page chose m (send: tell the host)      m === current: nothing; m unknown (fx.knows): nothing, false
//     follow(m)           a frame shows the host's mode m (no send)   as set(m, false), when m differs and is a mode
//     hello(want)         a new session: the host's mode, set again  the current is cleared (null), then as set(want, false)
//     rebuilt()           the host's machine was built anew          stream: a page that leads retells its target, else adopts
//   a slider mode entered: the sliders on the target (redraw), the hint, streaming on for stream, the adoption armed;
//   a non-slider mode: idle (the ghost is the host's), streaming off, the adoption dropped.
//   the leases: a lost lease changes nothing here (the gate re-locks: web/control/state/pageState.js lease).

export const isSlider = (m) => m === 'stream' || m === 'move'; // the target is the sliders'

/**
 * @param {{ store: { get: () => any, setMode: (m: any) => void }, fx: Record<string, (...a: any[]) => any> }} o
 * fx: knows(m) whether the host has mode m; pick(m) its template; collision(on); moveShow(on); catcherShow(on); machineReset();
 * moveCancel(); scriptCancel(); inspectClear(); sendMode(m); hint(m); redraw(); streaming(on); adoptEnter(m); idle(); adoptDrop();
 * leads(); retell()
 */
export function createModeController({ store, fx }) {
  const mode = () => store.get().mode;
  // m chosen (send: the host is told: fx.sendMode, whose wait the inflight store holds) or shown (follow, hello: no send)
  function set(m, send = true) {
    if (m === mode())
      return false;
    if (!fx.knows(m))
      return false; // not a mode the host has: no row, nothing shown or sent
    store.setMode(m);
    const slider = isSlider(m);
    fx.pick(m); // its template: six axes (Stream, Move), the menu (Script), Auto's words, Hold's
    fx.collision(slider);
    fx.moveShow(m === 'move');
    fx.catcherShow(m === 'balance');
    fx.machineReset();
    fx.moveCancel();
    fx.scriptCancel();
    if (!slider)
      fx.inspectClear(); // no target of the user's to check: the heat map goes
    if (send)
      fx.sendMode(m);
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
    return true;
  }
  return {
    mode,
    set,
    /** a new session: the host's mode is set again, even when this page showed the same one (the current is cleared first) */
    hello(want) {
      store.setMode(null);
      return set(want, false);
    },
    /** a frame shows the host's mode m: taken when it is a mode the host has and is not the one shown */
    follow(m) {
      if (m !== mode())
      return set(m, false);
      return false;
    },
    /** the host's machine was built anew: in Stream a page that leads tells its target again; one that does not adopts the host's */
    rebuilt() {
      if (mode() !== 'stream')
        return;
      if (fx.leads())
        fx.retell(); else
        fx.adoptEnter(mode());
    },
  };
}
