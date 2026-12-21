// The monitor's page (web/index.html) painted from monitorView (view.js): the state, the layers, the legs, the facts and the states'
// definitions, one section each. Builds its nodes once and writes text into them after; takes no input of its own (the toggle is
// main.js's).
import { el, put as putText } from 'hwc/ui/dom.js';
import { fixed } from '../shared/numfmt.js';

const h = el;
// a missing value reads as a dash (the legs and facts tables); the write itself is the kit's (no no-op churn)
const put = (n, text) => putText(n, text == null || text === '' ? '–' : String(text));
const say = (n, text) => {
  const t = text ?? '';
  if (n.textContent !== t)
  n.textContent = t;
};
const shown = (n, text) => {
  n.hidden = !text;
  put(n, text);
};
const MARK = { ok: 'ok', here: 'here', unjudged: 'not judged' };

// the state: its title in its tone, what it means, the machine's own words, what to do next, the legs it names
function bannerSection() {
  const [title, means, why, next, named] = [h('p', { class: 'state-title' }), h('p', { class: 'means' }), h('p', { class: 'why' }),
    h('p', { class: 'next' }), h('p', { class: 'named' })];
  const node = h('section', { class: 'banner', 'aria-live': 'polite' }, h('div', { class: 'label' }, 'Board state'), title, means, why, next, named);
  return {
    node,
    paint(b) {
      node.dataset.tone = b.tone;
      put(title, b.title);
      put(means, b.means);
      shown(why, b.why ? `The machine says: ${b.why}` : '');
      shown(next, b.next ? `Next: ${b.next}` : '');
      shown(named, b.legs?.length ? `Legs ${b.legs.map((i) => `L${i}`).join(', ')}` : '');
    },
  };
}

// the layers, top first: each passed, here, or not judged; the one here names its state, the others list theirs (in the title)
function layersSection() {
  const ladder = h('ol', { class: 'ladder' });
  return {
    node: h('section', { class: 'layers' }, h('h2', {}, 'Layers'), ladder),
    paint(rows) {
      if (ladder.children.length !== rows.length) {
        ladder.replaceChildren(...rows.map((r) => h('li', {}, h('span', { class: 'lname' }, r.layer), h('span', { class: 'mark' }), h('span', { class: 'lstates' }))));
      }
      rows.forEach((r, i) => {
        const li = /** @type {HTMLElement} */ (ladder.children[i]);
        const lstates = /** @type {HTMLElement} */ (li.children[2]);
        const here = r.states.find((s) => s.here);
        const words = r.states.map((s) => s.title).join(' · ');
        li.dataset.mark = r.mark;
        li.dataset.tone = here?.tone ?? '';
        put(li.children[1], MARK[r.mark]);
        say(lstates, here ? here.title : ''); // the other layers' states: in the title, and in the definitions
        lstates.title = words;
      });
    },
  };
}

// the six legs: drive state, crank angle, crank speed; a leg the state names stands out
function legsSection() {
  const rows = [0, 1, 2, 3, 4, 5].map((i) => {
    const cells = { drive: h('td'), crank: h('td', { class: 'num' }), speed: h('td', { class: 'num' }) };
    return { tr: h('tr', {}, h('th', { scope: 'row' }, `L${i}`), cells.drive, cells.crank, cells.speed), ...cells };
  });
  const head = h('thead', {}, h('tr', {}, h('th', {}, ''), h('th', {}, 'drive'), h('th', { class: 'num' }, 'crank °'), h('th', { class: 'num' }, 'speed °/s')));
  return {
    node: h('section', { class: 'legs' }, h('h2', {}, 'Legs'), h('table', {}, head, h('tbody', {}, ...rows.map((r) => r.tr)))),
    paint(legs) {
      legs.forEach((r, i) => {
        const row = rows[i];
        row.tr.dataset.named = r.named ? 'yes' : '';
        row.drive.dataset.drive = r.drive ?? '';
        put(row.drive, r.drive);
        put(row.crank, fixed(r.crankDeg, 2));
        put(row.speed, fixed(r.speedDps, 1));
      });
    },
  };
}

// the facts, by group (machine, host, link): built on the first paint, their values written after
function factsSection() {
  const node = h('section', { class: 'facts' });
  let cells = null;
  return {
    node,
    paint(groups) {
      if (!cells) {
        cells = groups.map(([, rows]) => rows.map(() => h('dd')));
        node.replaceChildren(...groups.map(([name, rows], g) => h('div', { class: 'fgroup' }, h('h2', {}, name),
          h('dl', {}, ...rows.flatMap(([k], j) => [h('dt', {}, k), cells[g][j]])))));
      }
      groups.forEach(([, rows], g) => rows.forEach(([, v], j) => put(cells[g][j], v)));
    },
  };
}

// the states' definitions (hello.boardStates), by layer: drawn once per table
function defsSection() {
  const node = h('section', { class: 'defs' });
  let drawn = null; // the table drawn, by content: a reconnect's equal hello leaves the open definitions open
  const entry = ([, s]) => [h('dt', { 'data-tone': s.tone }, s.title), h('dd', {}, s.means, s.next ? h('span', { class: 'dnext' }, ` Next: ${s.next}.`) : '')];
  return {
    node,
    paint(table) {
      const key = table && JSON.stringify(table);
      if (!key || key === drawn)
        return;
      drawn = key;
      const byLayer = table.layers.map((layer) => h('div', { class: 'dgroup' }, h('h3', {}, layer),
        h('dl', {}, ...Object.entries(table.states).filter(([, s]) => s.layer === layer).flatMap(entry))));
      node.replaceChildren(h('details', {}, h('summary', {}, 'What each state means'), ...byLayer));
    },
  };
}

export function monitorPage(root) {
  const [banner, layers, legs, facts, defs] = [bannerSection(), layersSection(), legsSection(), factsSection(), defsSection()];
  root.append(banner.node, layers.node, legs.node, facts.node, defs.node);
  return {
    paint(v, table) {
      banner.paint(v.banner);
      layers.paint(v.layers);
      legs.paint(v.legs);
      facts.paint(v.facts);
      defs.paint(table);
    },
  };
}
