// The Show controls (the View menu's: viewmenu.js): one subsystem of the model alone, the others hidden or ghosted, or a part
// picked on the model (pick.js). Whether a pose can be reached is the host's to say (target.js, Go), never this module's.
import { GHOST } from '../shared/inspect.js';
import { checkbox, el, select } from 'hwc/control/ui.js';

/** onShow() follows a change of what is shown. */
export function showParts({ parts, rig }, { onShow = () => {} } = {}) {
  let pattern = '**', ghost = false;
  function applyView() {
    if (pattern === '**')
      parts.reset();
    else parts.isolate(pattern, ghost ? GHOST : 0);
    onShow();
  }
  const legs = rig.legs.map((_, i) => [`legs/leg_${i}`, `leg ${i}`]);
  const show = select('show', [['**', 'everything'], ...legs, ['platform', 'moving plate'],
    ['frame', 'frame'], ['legs/*/drive', 'drives (motor + gearbox)']], pattern,
  (p) => {
    pattern = String(p ?? '');
    dropPicked();
    applyView();
  }); // select's value: the option's own (a string here)
  const ghosted = checkbox('ghost the rest instead of hiding', false, (g) => {
    ghost = g;
    applyView();
  });
  const menu = show.root.querySelector('select');
  const dropPicked = () => {
    const o = /** @type {HTMLOptionElement | null} */ (menu.querySelector('option[data-picked]'));
    if (o && o.value !== pattern)
    o.remove();
  };
  return {
    controls: [show.root, ghosted.root],
    /** Show any pattern (a picked part): listed under `label` while it is shown. */
    show(p, label = p) {
      menu.querySelector('option[data-picked]')?.remove();
      if (![...menu.options].some((o) => o.value === p)) {
        const o = el('option', { value: p, 'data-picked': '' }, label);
        menu.append(o);
      }
      menu.value = pattern = p;
      applyView();
    },
    shown: () => pattern,
  };
}
