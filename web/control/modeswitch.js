// The mode switch at the top of Pose control (posecontrol.js): the host's modes (hello.modes, host/contract/modereg.py) as one
// seg with a group each (Hold | Streaming | Position | Auto: the host's `group`, never the page's). A mode that may not run now
// is locked, its title the host's words for why (modebar.js lockModes). It was the console's MODE row; it lives with the
// controls it switches (user 11-30).
import { el, seg, tag } from 'hwc/control/ui.js';

// modes: [[id, label, title, group]] (modebar.js modeList); onMode(id): a press, the chosen mode's too (refire: ask again)
export function modeSwitch({ modes, onMode }) {
  const groups = [];
  for (const [id, label, title, g] of modes) {
    let grp = groups.find((x) => x.caption === g);
    if (!grp)
      groups.push((grp = { caption: g, options: [] }));
    grp.options.push({ id, label, title: `${g.toLowerCase()}: ${title}`, attrs: { 'data-mode': id }, refire: true });
  }
  const ids = new Set(modes.map((m) => m[0]));
  // no modes (a host that lists none): seg takes no empty group list, so an empty row with the same API and nothing to press
  const s = groups.length ? seg({ groups, onChange: (id) => onMode(id), label: 'Mode' }) : null;
  const root = tag(s ? s.root : el('div', { class: 'segs' }), 'mode', 'bar.modes');
  root.classList.add('modesw');
  if (!s)
    return { root, show: () => {}, lock: () => {}, retitle: () => {} };
  return {
    root,
    // a mode chosen elsewhere (another page, the host): painted, never fired; a mode this switch does not list shows none
    show: (id) => s.set(ids.has(id) ? id : null),
    // lock(why) | lock(fn of the mode's id): the reason a mode waits, or null (see seg.js)
    lock: s.lock,
    // the host's words for a mode's title; a mode this switch does not list has none
    retitle: (id, title) => {
      if (ids.has(id))
      s.retitle(id, title);
    },
  };
}
