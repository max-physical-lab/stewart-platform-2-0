// The Rally window (a card on the desk, Rally mode): the wall practice (docs/rally.md) — the wall's setup (its distance
// from the machine's axis, its azimuth, the aim height over the plate top at home: host/rallylive.py AIM, sent as
// {type: rally}; a new one is a new orbit, the host enters the mode again), the sim world's own wall offset (how far
// the real face stands from the taped distance: what the host has to learn), Serve (a ball dropped still onto the
// plate center: the sim's hand, the same {type: sim, action: drop} as the Pitcher's), and what the host did: the
// rally's hits, the longest, the last strike's contact error, and what it has learned of the wall (its face's offset
// and the wall's restitution, host/wallearn.py). In the scene: the wall's face as the host believes it now (the taped
// one plus what it has learned) with the aim mark. Nothing here plans or measures: the numbers are the host's
// (frame host.ret.rally); no input handling is added to the view (the wall is not pickable).
import { button, el, note, slider, tag } from '../ui.js';

const token = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
const PHASES = { approaching: 'going home', waiting: 'waiting for the serve: Serve, or drop one (Pitcher)',
  watching: 'watching the ball', planned: 'strike planned', struck: 'struck: the ball is off to the wall',
  resting: 'a ball is resting on the plate: Serve again',
  'off line': 'off line: cannot reach home (Enable, or another mode)' };
const SERVE = { xy: [0, 0], height: 600, v: [0, 0] }; // mm above the plate top, still (rally/trial.py SERVE)
const WIDTH = 1200, ABOVE = 400, BELOW = 150; // mm: the face drawn this wide, ABOVE the aim and BELOW the plate's top

function wallMesh(v) {
  const { THREE } = v;
  // basic materials (an unlit standard one drew nothing); the fill is faint: the wall can stand between the view and the machine
  const fill = new THREE.MeshBasicMaterial({ transparent: true, opacity: 0.1, side: THREE.DoubleSide, depthWrite: false });
  const edge = new THREE.LineBasicMaterial({ transparent: true, opacity: 0.8 });
  const aim = new THREE.MeshBasicMaterial({ side: THREE.DoubleSide, transparent: true, opacity: 0.95, depthTest: false });
  const face = new THREE.Mesh(new THREE.PlaneGeometry(WIDTH, 1), fill);
  face.add(new THREE.LineSegments(new THREE.EdgesGeometry(face.geometry), edge));
  const mark = new THREE.Mesh(new THREE.RingGeometry(28, 38, 40), aim);
  const root = new THREE.Group();
  root.name = 'rally-wall';
  face.rotation.x = Math.PI / 2; // the face's normal along the group's y
  mark.rotation.x = Math.PI / 2;
  mark.position.y = -1;
  mark.renderOrder = 3;
  face.renderOrder = 1;
  root.add(face, mark);
  for (const o of [face, mark, ...face.children]) o.raycast = () => {}; // never a target of a press
  root.visible = false;
  v.scene.add(root);
  const paint = () => {
    for (const m of [fill, edge]) m.color.set(token('--accent') || '#a5631f');
    aim.color.set(token('--amber') || '#f1b35b');
  };
  paint();
  v.stage.watchTheme(() => { paint(); v.render(); });
  // w: {n: [x, y] the unit normal into the room, d: mm (the face {n·p = d}), aim: [x, y, z] its aim point, top: the plate's top z}
  const place = (w) => {
    const z0 = w.top - BELOW, h = w.aim[2] - z0 + ABOVE;
    root.position.set(w.aim[0], w.aim[1], z0);
    root.rotation.set(0, 0, Math.atan2(-w.n[0], w.n[1])); // the group's y along ±n
    face.scale.y = h;
    face.position.z = h / 2;
    mark.position.z = w.aim[2] - z0;
  };
  return { root, place };
}

// send(msg): the link's command; desk: the page's windows; v: the viewer.
export function rallyCard(desk, send, v) {
  const status = note(2);
  const outs = Object.fromEntries(['hits', 'best', 'last', 'miss', 'wall', 'ew'].map((k) => [k, el('b', {}, '–')]));
  let on = false, drawn = '';
  const tell = (k) => (x) => { status.set(''); send({ type: 'rally', [k]: x }); };
  // the ranges and values are the host's (hello.rally: host/rallylive.py RANGE, the session's aim)
  const row = (k, unit, step, label = k) => slider({ label, unit, min: 0, max: 1, step, value: 0, onInput: () => {}, onChange: tell(k) });
  const rows = { distance: row('distance', 'mm', 5), azimuth: row('azimuth', 'deg', 1), height: row('height', 'mm', 10),
    offset: row('offset', 'mm', 1, 'tape error') };
  rows.offset.root.title = 'the simulated world: how far the real face stands from the taped distance (mm, + toward the machine)';
  const serve = button('Serve', () => send({ type: 'sim', action: 'drop', ...SERVE }), true);
  serve.title = 'drop a ball still onto the plate center, as the rally begins';
  const readout = el('div', { class: 'readout four' }, el('span', {}, 'hits ', outs.hits), el('span', {}, 'best ', outs.best),
    el('span', {}, 'last ', outs.last), el('span', {}, 'contact off ', outs.miss), el('span', {}, 'wall ', outs.wall),
    el('span', {}, 'e_w ', outs.ew));
  const win = desk.add({ id: 'rally', kind: 'card', title: 'Rally', sizes: ['m'], widths: { m: 286 },
    body: [rows.distance.root, rows.azimuth.root, rows.height.root, rows.offset.root,
      el('div', { class: 'cells four' }, serve), readout, status.root] });
  tag(win.root, 'rally', 'rally.aim');
  const wall = wallMesh(v);
  const put = (node, text) => { if (node.textContent !== text) node.textContent = text; };
  const hide = () => { if (wall.root.visible) { wall.root.visible = false; drawn = ''; v.render(); } };

  return {
    win,
    // hello.rally: {aim, range, ball}
    hello(m) { // every (re)connect: the session's setup and ranges; nothing of the last session's rally
      const r = m.rally;
      status.set('');
      for (const o of Object.values(outs)) put(o, '–');
      hide();
      if (!r) return;
      for (const [k, s] of Object.entries(rows)) {
        s.span(...r.range[k]);
        s.set(r.aim[k]);
      }
    },
    failed(message) { status.set(message, 'bad'); }, // a refused setup or mode (refusals.js)
    show(o) {
      on = o;
      win.show(o);
      if (!o) hide();
      v.render();
    },
    frame(f) {
      const r = f.host?.ret, y = r?.rally;
      if (!on || !y) { hide(); return; }
      const key = [...y.wall.n, y.wall.d, ...y.wall.aim, y.wall.top].map((x) => x.toFixed(2)).join();
      if (key !== drawn || !wall.root.visible) { // the host's belief moves a fraction of a mm a bounce: drawn when it does
        wall.place(y.wall);
        wall.root.visible = true;
        drawn = key;
        v.render();
      }
      put(outs.hits, `${y.streak}${y.hits > y.streak ? ` (${y.hits} in all)` : ''}`);
      put(outs.best, String(y.best));
      put(outs.last, y.last == null ? '–' : `${y.last}${y.end ? ` · ${y.end}` : ''}`);
      put(outs.miss, y.miss == null ? '–' : `${y.miss.toFixed(1)} mm`);
      const L = y.learn;
      put(outs.wall, L.nOffset ? `${L.offset >= 0 ? '+' : ''}${L.offset.toFixed(1)} ±${L.sigma.toFixed(1)} mm (${L.nOffset})` : 'taped');
      put(outs.ew, `${L.ew.toFixed(3)}${L.nEw ? ` (${L.nEw})` : ''}`);
      const lost = y.end && !y.streak && r.phase !== 'approaching';
      const why = r.binding && r.phase === 'watching' ? ` — last plan stopped by ${r.binding}` : '';
      status.set(`${lost ? `rally ended (${y.end}) after ${y.last}: ` : ''}${PHASES[r.phase] ?? r.phase}${why}`,
        r.binding && r.phase === 'watching' ? 'warn' : lost ? 'warn' : '');
    },
  };
}
