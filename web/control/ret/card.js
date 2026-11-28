// The Return window (a card on the desk, Return mode): where the host should
// send the ball it strikes — the target's distance from the machine's axis,
// its azimuth and its height above the plate top at home (host/returner.py
// target_of) — sent as {type: return} (host/commands.py aim), and what the
// host planned or did: the phase, the strikes so far, the strike's tilt,
// normal speed, flight time and its own predicted landing error σ_L, or the
// limit that stopped a plan. In the scene: a ring at the target (world mm, the
// host's) and the planned contact point. Nothing here plans: the numbers are
// the host's (frame host.ret).
import { el, note, slider, tag } from '../ui.js';

const token = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
const PHASES = { approaching: 'going home', waiting: 'waiting for a ball: throw one (Pitcher)',
  watching: 'watching the ball', planned: 'strike planned', struck: 'struck',
  resting: 'a ball is resting on the plate: throw it (Pitcher) to play',
  'off line': 'off line: cannot reach home (Enable, or another mode)' };

function marker(v) {
  const { THREE } = v;
  const mat = new THREE.MeshBasicMaterial({ transparent: true, opacity: 0.9, depthWrite: false, side: THREE.DoubleSide });
  const ring = new THREE.Mesh(new THREE.RingGeometry(40, 50, 48), mat);
  const dot = new THREE.Mesh(new THREE.SphereGeometry(6, 16, 8), mat);
  const root = new THREE.Group();
  root.name = 'return-target';
  root.add(ring, dot);
  root.visible = false;
  for (const o of [ring, dot]) o.renderOrder = 3;
  v.scene.add(root);
  const paint = () => mat.color.set(token('--amber') || '#f1b35b');
  paint();
  v.stage.watchTheme(() => { paint(); v.render(); });
  return { root, ring, dot };
}

// send(msg): the link's command; desk: the page's windows.
export function returnCard(desk, send, v) {
  const status = note(2);
  const outs = Object.fromEntries(['struck', 'tilt', 'u', 'tf', 'sigma'].map((k) => [k, el('b', {}, '–')]));
  let on = false;
  const tell = (k) => (x) => { status.set(''); send({ type: 'return', [k]: x }); };
  // the ranges and values are the host's (hello.ret: host/commands.py AIM_RANGE, the session's aim)
  const row = (k, unit, step) => slider({ label: k, unit, min: 0, max: 1, step, value: 0, onInput: () => {}, onChange: tell(k) });
  const rows = { distance: row('distance', 'mm', 10), azimuth: row('azimuth', 'deg', 1), height: row('height', 'mm', 10) };
  const readout = el('div', { class: 'readout four' }, el('span', {}, 'struck ', outs.struck), el('span', {}, 'tilt ', outs.tilt),
    el('span', {}, 'u ', outs.u), el('span', {}, 'flight ', outs.tf), el('span', {}, 'σ_L ', outs.sigma));
  const win = desk.add({ id: 'return', kind: 'card', title: 'Return', sizes: ['m'], widths: { m: 286 },
    body: [rows.distance.root, rows.azimuth.root, rows.height.root, readout, status.root] });
  tag(win.root, 'return', 'ret.aim');
  const mk = marker(v);
  const put = (node, text) => { if (node.textContent !== text) node.textContent = text; };

  return {
    win,
    // hello.ret: {aim, range}
    hello(m) { // every (re)connect: the session's aim and ranges; nothing of the last session's strike
      const r = m.ret;
      status.set('');
      for (const o of Object.values(outs)) put(o, '–');
      if (!r) return;
      for (const [k, s] of Object.entries(rows)) {
        s.span(...r.range[k]);
        s.set(r.aim[k]);
      }
    },
    failed(message) { status.set(message, 'bad'); }, // a refused aim (refusals.js)
    show(o) {
      on = o;
      win.show(o);
      mk.root.visible = o && mk.root.visible;
      v.render();
    },
    frame(f) {
      const r = f.host?.ret;
      if (!on || !r) { if (mk.root.visible) { mk.root.visible = false; v.render(); } return; }
      mk.ring.position.set(...r.target);
      mk.dot.position.set(...(r.strike?.contact ?? r.target));
      mk.dot.visible = !!r.strike;
      if (!mk.root.visible) { mk.root.visible = true; v.render(); }
      const s = r.strike;
      put(outs.struck, String(r.struck));
      put(outs.tilt, s ? `${s.theta.toFixed(1)}° @ ${s.phi.toFixed(0)}°` : '–');
      put(outs.u, s ? `${Math.round(s.u)} mm/s` : '–');
      put(outs.tf, s ? `${s.tf.toFixed(2)} s` : '–');
      put(outs.sigma, s ? `${Math.round(s.sigmaL)} mm` : '–');
      const lead = r.early?.lead == null ? 'never in time' : `${Math.round(r.early.lead * 1e3)} ms ahead`;
      const why = r.binding && r.phase === 'watching' ? ` — last plan stopped by ${r.binding}`
        : r.onLaunch && r.phase === 'planned' ? ` on the launch (the camera: ${lead})` : '';
      status.set(`${PHASES[r.phase] ?? r.phase}${why}`, r.binding && r.phase === 'watching' ? 'warn' : '');
    },
  };
}
