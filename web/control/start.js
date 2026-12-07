// The control page's startup (loader.js draws each stage): main.js hands in `build`, which
// makes the panels once the host's hello and the model are in.
import { boot } from '../shared/boot.js';
import { askAt } from '../shared/inspect.js';
import { makeLink } from './link.js';
import { codeLoaded, draw, finish, startup } from './loader.js';
import { readinessRouter } from './earlyready.js';
import { hubTarget } from './hubtarget.js';

// The model is tessellated for fabrication (1.3 M triangles; the bearings alone 0.7 M): the page draws it simplified within
// 0.3 % of each part's extent (0.07 mm on a bearing; hwc/web/shared/simplify.js), a fraction of the triangles, no visible change.
const SIMPLIFY = 0.003;

// Startup (loader.js draws each stage as it goes): the host's line opens at
// once, so its session builds while the model downloads (web/shared/boot.js); the
// panels are built on its hello, and the page is up once the first frame is drawn.
export async function start(build) {
  codeLoaded();
  askAt(() => hubTarget.origin()); // the geometry questions (place, heat, simulate, ...) go to the hub the line is on, not the one that served the page
  // held: the latest frame before the panels; alarms: the session's errors before them (shown by them)
  let hello = null, ui = null, early = [], drawn = false, held = null;
  const alarms = [];
  const readiness = readinessRouter(); // the readiness pushes: kept until the panels exist (earlyready.js)
  const tell = (f) => (...a) => { f(...a); draw(); };
  startup.begin('host', 'connecting');
  await hubTarget.settle(); // a kept ?hub= only to a hub the line can move to now (hubtarget.js)
  const link = makeLink({
    onOpen: tell(() => { startup.wait('host', 'waiting for the session'); ui?.linkUp(); }), // the link is back: the gate's locks follow (the other controls wait for it)
    onWarming: tell((m) => startup.steps('host', m.step, m.of, `building: ${m.name}`)),
    onHello: (h) => {
      hello = h;
      held = null; // the session's frames are the ones after its hello
      alarms.length = 0; // an earlier session's
      readiness.hello();
      startup.end('host', h.build ? `build ${h.build.slice(0, 7)}` : '');
      if (ui) ui.hello(h); else early.forEach((f) => f());
    },
    onFrame: (f) => { if (ui) shown(f); else held = f; }, // a paused session sends one (its still) and no more
    onPlan: (p) => ui?.planned(p),
    onRanges: (r) => ui?.ranges(r),
    onThrow: (t) => ui?.thrown(t),
    onPreview: (t) => ui?.preview(t),
    onReadiness: (r) => readiness.push(r),
    onCal: (m) => ui?.cal(m),
    onTrial: (t) => ui?.trial(t),
    onRecorded: (r) => ui?.recorded(r),
    onRuns: (m) => ui?.runs(m),
    onJobStopped: (m) => ui?.event(m),
    onFan: (m) => ui?.fan(m),
    onRefused: (r) => ui?.refused(r),
    onError: (e) => { // a fatal one closes the line: a new session on reconnect
      if (ui) ui.error(e);
      else if (e.fatal) lost(`${e.message} — reconnecting`); else alarms.push(e);
    },
    onDown: (m) => (ui ? ui.down(m) : lost(m)),
  });
  function lost(why) { // the line dropped before the panels: they wait for the next session's hello
    hello = held = null;
    startup.reopen('host', why);
    draw();
  }
  const app = await boot(document.body, null, { coalesce: true, simplify: SIMPLIFY, progress: { // the windows are the readout
    begin: tell(startup.begin), bytes: tell(startup.bytes), end: tell(startup.end) } });
  if (!hello) await new Promise((r) => early.push(r)); // the drive limits and scripts come with it
  startup.begin('ui');
  ui = build(app, link, hello);
  ui.hello(hello);
  readiness.built(ui);
  startup.end('ui');
  startup.begin('frame', 'waiting for the host');
  draw();
  if (held) shown(held);
  held = null;
  alarms.splice(0).forEach((e) => ui.error(e));

  function shown(f) {
    ui.frame(f);
    if (!drawn) { drawn = true; firstFrame(app.v); }
  }
}

// the first frame is up once it is drawn: now, not in the next animation frame (its shaders
// compile in this draw; the bar goes in the same paint the frame comes up in)
function firstFrame(v) {
  v.flush();
  startup.end('frame');
  finish();
}
