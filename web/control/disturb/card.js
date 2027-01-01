// The Disturb card on the desk: the cap (a percentage of the host's top, for the hands), what the host measured of each load (the
// newest few, as responses) and the charts below. The action (Drag | Rotate | Hit) is the dock's (guia.js) and the cap is the view's
// (view.js): the card shows the cap and reports it. The window's width is the dock's (guia.js).
import { setVar } from 'hwc/control/style.js';
import { timeChart } from 'hwc/control/chart/timechart.js';
import { num } from 'hwc/ui/format.js';
import { el, put, slider } from 'hwc/control/ui.js';
import { inlineNote } from 'hwc/control/notice/index.js';
import { mark, verdict } from './model.js';
import { dockPx } from './guia.js';
import { makeCard } from 'hwc/control/window/card.js';

// desk: the desk; onSet({pct}): the cap as the card moves it
export function disturbCard(desk, { onSet = (..._a) => {} } = {}) {
  const status = inlineNote();
  let pct = 100, feed = null; // feed: set by configure (the charts read it)
  const capSlider = slider({ label: 'Cap', unit: '%', min: 0, max: 100, step: 1, value: pct, onInput: (x) => {
    pct = x;
    onSet({ pct });
  } });
  const list = el('ol', { class: 'dist-events', 'data-min': 'm' });
  const chart = (unit, series) => {
    const c = el('canvas');
    timeChart(c, feed, { unit, range: { floor: 0.5 }, ticks: (lo, hi) => [0, hi], series });
    return setVar(el('div', { class: 'chart' }, c), '--chart-h', '64px');
  };
  const mini = el('span', { class: 'mini', 'data-c': 'only' }, '');

  // one size: the dock's width is the open state's (dockPx), set again whenever the desk sets the size
  let dock = null; // the window's element, once the desk has made it
  const { win: w, failed } = makeCard(desk, { status, id: 'disturb', title: 'Disturb', sizes: ['m'], widths: { m: 300 },
    sized: () => {
      if (dock)
      setVar(dock, '--win-w', dockPx(dock));
    },
    head: [], end: [mini],
    body: [capSlider.root, status.root, list, el('div', { 'data-min': 'l', class: 'dist-charts' })] });
  dock = w.root;
  setVar(dock, '--win-w', dockPx(dock));

  return {
    win: w,
    // hello.sim.disturb: {sample, gesture} | null (a real machine: nothing to disturb with)
    configure(d, theFeed) {
      status.set(''); // a status from before this hello (a refusal) is stale: it clears on every connect (#241)
      if (theFeed && !feed) {
        feed = theFeed;
        w.root.querySelector('.dist-charts').append(
          chart('N', [{ get: (b) => b.dF, color: '--red', label: (b) => num(b.dF, 2) },
            { get: (b) => b.dM, color: '--pose-yaw', label: (b) => num(b.dM, 3) }]),
          chart('mm', [{ get: (b) => b.dDev, color: '--sky', label: (b) => num(b.dDev, 3) }]));
      }
      w.show(!!d);
    },
    // the cap moved elsewhere (echoed): the slider follows without a rebuild
    cap(p) {
      if (p !== pct) {
      pct = p;
      capSlider.set(pct);
    }
    },
    // the frame's sim.disturb
    frame(d) {
      if (!d)
        return;
      const live = d.events.filter((e) => e.live).length;
      put(mini, live ? `${live} acting` : '');
      const shown = d.events.slice(-4).reverse();
      while (list.children.length > shown.length)
        list.lastChild.remove();
      shown.forEach((e, i) => {
        const li = list.children[i] ?? list.appendChild(el('li', {}, el('b'), el('span'), el('div', { class: 'muted' })));
        put(li.children[0], mark(e.metrics));
        put(li.children[1], ` ${e.say}${e.live ? ' · acting' : ''}`);
        put(li.children[2], verdict(e.metrics));
        li.className = !e.metrics.done ? 'open' : e.metrics.survived ? 'ok' : 'bad';
      });
    },
    status, // the window's one status line (web/control/window/defineWindow.js)
    failed,
  };
}
