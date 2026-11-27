// The Z-move page: the operator's smallest panel for the real (or emulated) machine's z axis. Type a Z (mm from pose 0, or drag), pick a speed,
// press Go: the host (host/realmove.py) certifies the way in the motion space, plans the minimum-jerk move (host/plan.py) and runs it.
// One time knob: Speed, the share of the fastest move the drives allow for this distance (T = Tmin / speed); Tmin comes from a dry plan
// the host answers whenever the target changes, so the page says how long Go will take before it is pressed. Enable, Release and Stop
// are the machine's power commands (host/fwpower.py rules, enforced by the host: the page only mirrors them). The page claims the lease
// once a second (host/realcmd.py: a page is read-only until it has claimed); a lost lease or a closed page stops the move (the host holds).
import { makeGauge } from './gauge.js';

/** @param {string} id @returns {any} */
const $ = (id) => document.getElementById(id);
const CAN = { enable: ['off', 'stopped'], release: ['on', 'stopped', 'fault'] };
const OTHERS = [0, 0, null, 0, 0, 0]; // x, y, z, roll, pitch, yaw: z is the page's, the rest 0
const DRY_MS = 250, ARM_MS = 3000, CLAIM_MS = 1000;

let ws = null, hello = null, frame = null, dryTmin = null, dryWhy = null, planning = false, armedAt = 0, dryTimer = 0, dryKey = '';
const gauge = makeGauge({ band: $('band'), tgt: $('tgt'), now: $('now'), hi: $('hi'), lo: $('lo'), box: $('gauge') });

const send = (m) => { if (ws?.readyState === 1) ws.send(JSON.stringify(m)); };
const say = (text, tone = '') => { $('msg').textContent = text; $('msg').className = `line ${tone}`; };
const pill = (el, text, tone = '') => { el.textContent = text; el.className = `pill ${tone}`; };
const targetZ = () => parseFloat($('z').value);
const speed = () => +$('sp').value / 100;
const mine = () => !!frame && !!hello && frame.driver === hello.you;
const power = () => frame?.host.power ?? { state: 'unknown', drives: [], fault: null, clearable: false };
const busy = () => !!frame && frame.mode !== 'idle';

function connect() {
  ws = new WebSocket(`${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/ws?progress=1`);
  ws.onopen = () => pill($('link'), 'connected', 'ok');
  ws.onclose = () => { pill($('link'), 'no host — retrying', 'bad'); hello = frame = null; render(); setTimeout(connect, 1000); };
  ws.onmessage = ({ data }) => {
    const m = JSON.parse(data);
    if (m.type === 'hello') onHello(m);
    else if (m.type === 'frame') { frame = m; render(); }
    else if (m.type === 'planned') onPlanned(m);
    else if (m.type === 'refused') onRefused(m);
    else if (m.type === 'error') say(m.message, 'bad');
  };
}

function onHello(m) {
  hello = m;
  const [lo, hi] = [m.space[0][2], m.space[1][2]];
  $('z').min = $('zr').min = lo; $('z').max = $('zr').max = hi;
  if (!Number.isFinite(targetZ()) || $('z').dataset.set !== '1') setZ(m.home[2]);
  gauge.range(lo, hi);
  send({ type: 'claim' });
}

function setZ(z, dry = true) {
  const [lo, hi] = [hello?.space[0][2] ?? -1e9, hello?.space[1][2] ?? 1e9];
  const v = Math.round(Math.min(hi, Math.max(lo, z)) * 2) / 2;
  $('z').value = $('zr').value = v;
  $('z').dataset.set = '1';
  gauge.target(v);
  if (dry) askDry();
  render();
}

// the host's dry plan for this target: how long the move takes at full speed (Tmin), or why it cannot be made
const keyNow = () => `${targetZ()}|${frame?.host.setpoint[2].toFixed(1)}|${power().state}`; // what a dry plan answers for
function askDry() {
  clearTimeout(dryTimer);
  dryTmin = null; dryWhy = null; dryKey = '';
  dryTimer = setTimeout(() => {
    dryTimer = 0;
    if (!mine() || power().state !== 'on' || busy() || planning || !Number.isFinite(targetZ())) return;
    dryKey = keyNow();
    send({ type: 'move', target: OTHERS.map((x) => x ?? targetZ()), speed: 1, dry: true });
  }, DRY_MS);
}

function onPlanned(m) {
  if (m.dry) { dryTmin = m.Tmin; dryWhy = null; render(); return; }
  planning = false;
  say(`moving: ${m.T.toFixed(2)} s (fastest ${m.Tmin.toFixed(2)} s, ${m.binding ? `${m.binding.kind} limit, leg ${m.binding.leg}` : 'already there'})`, 'ok');
  render();
}

function onRefused(m) {
  if (m.re === 'move') {
    if (planning) { planning = false; say(m.message, 'bad'); }
    else { dryWhy = m.message; }
  } else if (m.re !== 'claim' || /another|holds/.test(m.message ?? '')) say(m.message, 'bad');
  render();
}

function go() {
  if (!Number.isFinite(targetZ())) return;
  planning = true;
  say('planning the way… (a rest outside the motion space takes seconds to certify)', 'warn');
  send({ type: 'move', target: OTHERS.map((x) => x ?? targetZ()), speed: speed() });
  render();
}

function power_(action) { send({ type: 'power', action }); }

function release() {
  if (Date.now() - armedAt > ARM_MS) { armedAt = Date.now(); render(); setTimeout(render, ARM_MS + 50); return; }
  armedAt = 0;
  power_('release');
}

function render() {
  const p = power(), up = !!frame, ok = mine();
  pill($('lease'), !up ? '' : ok ? 'you drive' : frame.driver == null ? 'unclaimed' : 'another page drives', ok ? 'ok' : 'warn');
  pill($('power'), up ? `power ${p.state}${p.fault ? `: ${p.fault}` : ''}` : '', p.state === 'on' ? 'ok' : p.state === 'fault' ? 'bad' : 'warn');
  $('drives').replaceChildren(...p.drives.map((d) => Object.assign(document.createElement('i'), { className: d === 'on' || d === 'enabled' ? 'on' : d === 'tripped' ? 'bad' : '', title: d })));
  const tripped = p.drives.includes('tripped');
  $('enable').disabled = !(ok && CAN.enable.includes(p.state) && !tripped);
  $('release').disabled = !(ok && CAN.release.includes(p.state));
  const armed = Date.now() - armedAt <= ARM_MS && armedAt > 0;
  $('release').textContent = armed ? 'Confirm release' : 'Release';
  $('release').classList.toggle('arm', armed);
  $('clear').hidden = !p.clearable; $('clear').disabled = !ok;
  const z = Number.isFinite(targetZ());
  const blocked = !ok ? 'another page drives' : p.state !== 'on' ? `power is ${p.state}: Enable first` : frame.host.lost ? `pose unknown: ${frame.host.lost}`
    : busy() ? 'moving' : planning ? 'planning' : !z ? 'enter a Z' : null;
  $('go').disabled = !!blocked; $('go').title = blocked ?? 'plan and run the move';
  if (up) {
    const zn = frame.host.pose[2], zs = frame.host.setpoint[2];
    $('z-now').textContent = zn.toFixed(1); $('z-set').textContent = zs.toFixed(1);
    gauge.now(zn);
    $('fill').style.width = `${100 * (frame.host.move?.progress ?? 0)}%`;
    if (!busy() && !planning && !dryTimer && dryKey !== keyNow() && ok && p.state === 'on') askDry(); // (the setpoint moved: ask again)
  }
  $('sp-txt').textContent = `${$('sp').value} %`;
  $('time').textContent = dryWhy ? `✗ ${dryWhy}` : dryTmin == null ? '—'
    : dryTmin === 0 ? 'already there' : `takes ${(dryTmin / speed()).toFixed(2)} s (fastest ${dryTmin.toFixed(2)} s)`;
  $('time').className = `line ${dryWhy ? 'bad' : 'dim'}`;
  if (up && frame.host.folded) say(`folded: ${frame.host.folded}`, 'bad');
}

$('z').addEventListener('input', () => setZ(targetZ()));
$('zr').addEventListener('input', () => setZ(+$('zr').value));
$('z').addEventListener('keydown', (e) => { if (e.key === 'Enter' && !$('go').disabled) go(); });
$('sp').addEventListener('input', render);
$('home').addEventListener('click', () => hello && setZ(hello.home[2]));
$('dn').addEventListener('click', () => setZ(targetZ() - 5));
$('up').addEventListener('click', () => setZ(targetZ() + 5));
$('go').addEventListener('click', go);
$('enable').addEventListener('click', () => { say(''); power_('enable'); });
$('release').addEventListener('click', release);
$('clear').addEventListener('click', () => power_('clear'));
$('stop').addEventListener('click', () => { planning = false; power_('stop'); say('stopped: braked and holding. Enable resumes from here.', 'warn'); });
document.addEventListener('keydown', (e) => { // Esc stops anywhere; Space where it is not typed into a field
  if (e.key === 'Escape' || (e.key === ' ' && /** @type {HTMLElement} */ (e.target).tagName !== 'INPUT')) { e.preventDefault(); $('stop').click(); }
});
setInterval(() => { if (hello) send({ type: 'claim' }); }, CLAIM_MS);
connect();
render();
