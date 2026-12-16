// The runs both machines recorded, as data to manage (web/script.html, second card): each run is labelled with the machine it came from (emu or real: the
// only place a machine appears on this page, and only as a label), listed newest first, and can be inspected (its pose against time, read from the hub that
// recorded it), downloaded (its hwc.run/1 document) or deleted (two presses: it moves to that hub's trash). Playing a run back is the Playground's Recorder.
// The lists come from hubdata.js (every hub's /api/runs). A delete is the `runs delete` verb on this page's line, so it is of this page's own hub's runs; a run
// of the other hub has a link to that hub's own routines page, where it is the hub's own (a page sends commands to one hub only: its line).
import { bindLock, unbindLock } from '../gate/bind.js';
import { arming, button, el, num, put } from '../ui.js';
import { cmd } from '../proto/cmd.js';
import { playedWord } from '../routinefacts.js';
import { readHubs, readRun } from './hubdata.js';
import { makePlot } from './plot.js';

const MB = 1e6, POINTS = 600;
const size = (r) => `${num(((r.tape?.bytes ?? 0) + (r.doc?.bytes ?? 0)) / MB, 1)} MB`;
const facts = (r) => (r.legacy ? `before manifests · ${size(r)}` : [`${num(r.duration_s ?? 0, 1)} s`, r.ended ?? '?', playedWord(r), size(r)].filter(Boolean).join(' · '));

/** a run's document as the plot's input: the measured pose a sample, at most POINTS of them @param {any} doc */
export function poseSeries(doc) {
  const n = doc.t.length, step = Math.max(1, Math.ceil(n / POINTS)), idx = [];
  for (let i = 0; i < n; i += step)
    idx.push(i);
  if (idx[idx.length - 1] !== n - 1)
    idx.push(n - 1);
  const rows = idx.map((i) => doc.base[i].pose);
  return { t: idx.map((i) => doc.t[i]), end: doc.t[n - 1] || 1, lo: rows, hi: rows, line: true };
}

/** @param {{send: Function, gate: any, say: any, readHubs?: Function, readRun?: Function}} o */
export function makeRunData({ send, gate, say, readHubs: read = readHubs, readRun: doc = readRun }) {
  const arm = arming();
  const list = el('ul', { class: 'rlist rruns' });
  const plot = makePlot('the run', 'inspect a run');
  const title = el('div', { class: 'big' }), info = el('div', { class: 'muted rinfo' });
  const detail = el('section', { class: 'rdetail', hidden: '' }, title, info, plot.root);
  const note = el('div', { class: 'muted' });
  let hubs = [], shown = null, seq = 0;

  const refuse = (r) => say.set(r.message, 'bad');
  const unread = (why) => say.set(String(why?.message ?? why), 'bad');

  async function inspect(hub, run) {
    const mine = ++seq;
    shown = mark(hub, run);
    detail.hidden = false;
    put(title, run.label && run.label !== run.name ? run.label : run.name);
    put(info, `${hub.kind ?? hub.name} · ${facts(run)} · ${run.name}`);
    plot.draw(null);
    try {
      const d = await doc(hub, run.name);
      if (mine === seq)
        plot.draw(poseSeries(d));
    } catch (e) {
      if (mine === seq) {
        plot.draw(null);
        unread(`${run.name}: ${e.message}`);
      }
    }
  }

  const mark = (hub, run) => `${hub.name}/${run.name}`;
  // Delete: this hub's own run, two presses; another hub's run is that hub's page (its line is the one that may send the verb)
  const del = (hub, run) => (hub.self
    ? bindLock(button('Delete', () => {
      if (!arm.press(mark(hub, run))) {
        say.set(`press Delete again to move ${run.name} (${hub.kind ?? hub.name}) to the trash`, 'warn');
        return;
      }
      cmd.run(send, 'runs', 'delete', { name: run.name }, refuse); // (the hub tells the catalogue: main.js refreshes)
    }, { size: 'sm', variant: 'quiet' }), gate, 'runs.delete')
    : el('a', { class: 'rdl', href: `${hub.origin}/script.html`, target: '_blank', rel: 'noopener' }, `Delete on ${hub.kind ?? hub.name} ↗`));

  const row = (hub, run) => el('li', { class: 'rrow rrun', ...(mark(hub, run) === shown ? { 'aria-current': 'true' } : {}) },
    el('span', { class: 'rkind', 'data-kind': hub.kind ?? 'unknown' }, hub.kind ?? '?'),
    el('span', { class: 'rlabel' }, el('strong', {}, run.label && run.label !== run.name ? run.label : run.name), el('span', { class: 'muted' }, `${run.name} · ${facts(run)}`)),
    el('span', { class: 'ract' },
      button('Inspect', () => inspect(hub, run), { size: 'sm', variant: 'quiet' }),
      el('a', { class: 'rdl', href: `${hub.origin}/control.html?play=${encodeURIComponent(run.name)}`, target: '_blank', rel: 'noopener' }, 'Play ↗'), // (opens that hub's Playground playing it: the Recorder's playback)
      el('a', { class: 'rdl', href: `${hub.origin}/runs/${encodeURIComponent(run.name)}.json`, download: `${run.name}.json`, target: '_blank', rel: 'noopener' }, 'Download'),
      del(hub, run)));

  function draw() {
    for (const b of list.querySelectorAll('button'))
      unbindLock(b); // (the rows about to go: their gate subscriptions go with them)
    const rows = hubs.flatMap((h) => h.runs.map((r) => ({ h, r }))).sort((a, b) => (b.r.at ?? 0) - (a.r.at ?? 0));
    list.replaceChildren(...(rows.length ? rows.map(({ h, r }) => row(h, r)) : [el('li', { class: 'muted' }, 'no recorded runs yet: run a saved routine on the Playground')]));
    put(note, hubs.filter((h) => h.error).map((h) => h.error).join(' · '));
    if (shown && !rows.some(({ h, r }) => mark(h, r) === shown)) {
      shown = null;
      detail.hidden = true;
    }
  }

  async function refresh() {
    try {
      hubs = await read();
    } catch (e) {
      unread(e);
      return;
    }
    draw();
  }

  const root = el('div', { class: 'rdata' }, list, note, detail);
  return { root, refresh, forget() {
    arm.disarm();
  } };
}
