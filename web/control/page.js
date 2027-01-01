// build() composes the page's windows once (main.js start). Its lets are the
// late-bound handles Phase 5 justified (pick, bar, lib, refit, ...): a window's wiring reads two or more of them, so a per-window function would share them.
// The control page (web/control.html), built by build() once the host's hello and the model are in (main.js: start). The operator's panel of the machine. The
// host (host/server.py, Python) is the only controller; this page sends it
// commands over /ws (link.js) and draws what it reports. Its own tab, its own
// scene: what the user does here never touches the agent's page (agent.html).
//
// The solid machine is the platform where the machine says it is (the
// simulated world's true pose; a real machine's encoders); the translucent
// ghost is the target: the sliders' pose in Stream and Move, the host's
// setpoint in Script and Balance. One home, the host's (hello.home: the rest
// pose, motion_space JSON's): the sliders and the Pose chart read from it.
// Changing mode moves nothing by itself: a slider mode takes the host's
// target as it is (sync.js adopter) and sends none until a slider moves;
// Balance and Script go home on the host. Modes, which may run, which controls exist and who drives are the host's
// (hello.modes, readiness, verbs; frame.lease): every page sees the same machine. The page is a desk of windows (win/desk.js) and one
// console fixed at the top right (console.js: the machine, who drives, E-stop, modes, a sim's time and world): controls (light cards: Machine, Target, Script, Pitcher, Disturb),
// instruments (dark panels: Pose · Cranks, Drives, Tracking, Ball, Camera); every time chart reads one feed (chart/timechart.js).
import { makeBall } from '../shared/ball.js';
import { GHOST } from '../shared/inspect.js';
import { makeConsole } from 'hwc/control/console.js';
import { frameIn, orbit } from 'hwc/operator/camera.js';
import { makeCatch } from './catch/view.js';
import { makeFeed } from 'hwc/control/chart/timechart.js';
import { makeDisturb } from './disturb/view.js';
import { attachDrag } from 'hwc/control/drag.js';
import { makeGhost } from './ghost.js';
import { hubSwitch } from 'hwc/control/hubswitch.js';
import { juxtapose } from 'hwc/control/juxtapose/index.js';
import { ask } from '../shared/inspect.js';
import { showParts } from 'hwc/control/showparts.js';
import { makeLease } from 'hwc/control/lease.js';
import { machinePill } from 'hwc/control/machinepill.js';
import { adoptHello, lockModes, modeList, newer } from 'hwc/control/modebar.js';
import { createGate, gateFacts } from 'hwc/control/gate/gate.js';
import { ON, UNKNOWN, machineOn, stateOf, stateValue } from 'hwc/control/gate/powerstate.js';
import { modeSwitch } from 'hwc/control/modeswitch.js';
import { poseControl } from 'hwc/control/posecontrol.js';
import { movePanel } from 'hwc/control/move.js';
import { followPanel } from 'hwc/control/follow.js';
import { pauseControl } from 'hwc/control/pause.js';
import { consoleRefusal, makeRefusals } from 'hwc/control/refusals.js';
import { reasonSlot } from 'hwc/control/notice.js';
import { makeBinder } from 'hwc/control/window/defineWindow.js';
import { rowOf, setVerbs } from 'hwc/control/verbmsg.js';
import { rowOf as boardRow } from './gate/boardstate.js';
import { cmd } from 'hwc/control/proto/cmd.js';
import { HELP_TEXT, modeNames, PLAN, phoneGroups, registry, WINDOWS } from './plan.js';
import { BUS, layoutOf } from './plan.js';
import { byLeg } from './frameq.js';
import { instrumentsPanel } from './panels/instruments.js';
import { library, libraryMenu } from 'hwc/control/library.js';
import { palette } from 'hwc/control/palette.js';
import { attachPick } from 'hwc/control/pick.js';
import { makeRouter } from 'hwc/control/pointer.js';
import { TOOLS } from './tools.js';
import { posePanel } from 'hwc/control/pose.js';
import { show } from 'hwc/ui/format.js';
import { heldWords, setWords, words } from 'hwc/control/hostwords.js';
import { errorWords, log } from 'hwc/control/plain.js';
import { calibrating, holdOf } from './power/recovery.js';
import { icon } from './disturb/gicons.js';
import { THEME_KEY } from '../shared/theme-key.js';
import { powerCard } from 'hwc/control/power.js';
import { POWER_RIG } from './power/rig.js';
import { scriptCard } from 'hwc/control/scriptcard.js';
import { askRanges, goalOf } from 'hwc/control/sync.js';
import { createModeController, isSlider } from 'hwc/control/state/modeController.js';
import { createTargetController } from 'hwc/control/state/targetController.js';
import { inflight } from 'hwc/control/proto/inflight.js';
import { certifyingOf } from 'hwc/control/proto/certifying.js';
import { has, targetHint } from './status.js';
import { viewCube } from 'hwc/operator/viewcube.js';
import { makeDesk } from 'hwc/control/win/desk.js';
import { phoneShell } from 'hwc/control/win/phone.js';
import { uncovered } from 'hwc/control/win/uncovered.js';
import { fanPanel } from 'hwc/control/panels/fan.js';
import { recorderPanel } from 'hwc/control/panels/recorder.js';
import { makePlayback, replaying } from 'hwc/control/playback/index.js';
import { hubTarget } from 'hwc/control/hubtarget.js';
import { busFrom } from 'hwc/control/bus.js';
import { createPageState } from 'hwc/control/state/pageState.js';
export function build(app, link, first) {
  const ghost = makeGhost(app), feed = makeFeed(); // the target
  // build()'s own, set once below and read by build's closures only (bar: the bar card; lib: the Components card)
  let bar = null, lib = null, playback = null, both = null, refit = /** @type {(smooth?: boolean) => void} */ (() => {}); // playback: the Recorder's (web/control/playback/), made once the bus is
  const hubs = hubSwitch({ onSwitch: (h) => link.retarget(h.port), rowOf: boardRow }); // top center: SIM | REAL, this tab's machine (hubswitch.js); a press moves the line
  // the console, the switcher, Components, the two-machine strip, and while a recording plays its bar alone: fixed, nothing laid over them
  const band = () => (document.body.dataset.replaying ? [playback?.bar.root] : [bar?.root, hubs.root, both?.strip, lib?.fab]);
  const desk = library(makeDesk({ plan: PLAN, registry, key: 'stewart.layout', obstacles: () => [bar?.root, document.querySelector('.viewcube')].filter(Boolean),
    band }), { registry, key: 'stewart.library' });
  // build()'s own, read by build's closures only: ball (the simulated ball, rebuilt on a new plant), plateTop (its plant's height, hello),
  // shown (the last drawn pose and joints, the redraw check). The host facts live in the store (state/pageState.js) and are read
  // through helloOf/modesOf/powered below: a second copy of one could disagree with the gate about power, modes or the last hello.
  let ball = null, plateTop = null, shown = null;
  const store = createPageState({ link: link.up(), ready: first.readiness, hello: first, power: stateValue(first.power) }), modeOf = () => store.get().mode; // the shared facts (state/pageState.js)
  setVerbs(first.verbs); // the first hello's rows, before any card asks (the verbs step re-reads them at every hello)
  const helloOf = () => store.get().hello, modesOf = () => (helloOf()?.modes ? modeNames(helloOf()) : []), powered = () => store.get().power === ON;
  const follow = followPanel({ changed: () => {
    if (modeOf() === 'stream')
    pose.retell();
  } }); // Stream's knob: its omega rides on every stream target
  const target = createTargetController({ streamTo: (p) => cmd.run(link.send, 'stream', null, { target: p, ...follow.arg() }, (r) => refusals.refused(r)), paused: () => pause.paused(), retell: () => pose.retell(), ask: () => pose.ask() }, { sliderModes: ['stream', 'move'], kindOf: (f) => f.sim.kind });
  const { lead, wanted, built } = target; // the target as it agrees with the host (state/targetController.js)

  // ---- windows, in the order a phone stacks them ----
  // the one gate (gate/gate.js; facts read at each ask: the lease and the pause made above it; lock() tells the subscribers); the sliders' send waits for the Go (Move) or the target (Stream)
  const gate = createGate(() => {
    const s = store.get();
    return { up: s.link, paused: s.paused, off: s.power !== 'on', state: s.power, lead: s.lease, readiness: s.ready, playback: s.playback, calibrating: s.calibrating, held: s.held, heldModes: ['balance'], row: rowOf };
  });
  const lease = makeLease({ send: link.send, who: 'playground', up: link.up, refused: (r) => refusals.refused(r) }), pill = machinePill({ name: 'Stewart 2.0', short: 'Stewart' }); // who drives (lease.js); which machine
  const pause = pauseControl((on) => sim('pause', { on }), { busy: () => router.busy(), up: () => link.up(), changed: () => store.setPaused(pause.paused()) }); // the session's: every page shows it
  const sendWhy = (m = modeOf()) => gate.why(m === 'move' ? 'move' : 'stream');
  const power = powerCard(desk, link.send, { gate, ...POWER_RIG }),
    recorder = recorderPanel(desk, link.send, gate, { play: (n) => playback.enter(n), exit: () => playback.exit() }); // recorder: its window is in the Components menu, off the first desk
  const fan = fanPanel(desk, link.send, gate); // the cooling fan (panels/fan.js): in the Components menu, off the first desk
  let pose = null; // build()'s own, late-bound: built below, and the wiring above reads it only inside its callbacks
  const targetReason = reasonSlot(); // the Target window's one reason line (notice.js): lanes by card order, top to bottom: pose 0, move 1, script 2, auto 3
  const move = movePanel({ running: link.up, reason: targetReason.lane(1, { visible: () => modeOf() === 'move' }), go: (at, speed) => {
    target.sentOwn();
    cmd.run(link.send, 'move', null, { target: at, speed }, (r) => refusals.refused(r));
  },
    getTarget: () => pose.pose(), decided: () => pose.decided(), tell: (text, tone) => poseCtl.status.set(text, tone),
    look: (job) => cmd.run(link.send, 'job', null, { job }, (r) => refusals.refused(r)) });
  pose = posePanel({
    reason: targetReason.lane(0, { visible: () => modeOf() === 'stream' }),
    home: first.home, extent: first.space,
    host: (body, signal) => ask('place', body, { signal }), show: (v) => ghost.show(v), // target.js decides, the ghost draws
    stream: (p) => stream(p), onDecided: () => move.decision(), // target.js decides when (Stream, the page leading); false: not sent (paused)
    onAsk: (p, box) => { // band.js; paused: asked on Resume
      askRanges({ slider: slider(modeOf()), up: link.up(), hasRanges: has('ranges'), isPaused: pause.paused(), wanted, send: link.send, pose: p, box, onRefused: (r) => refusals.refused(r) });
    },
    tail: [...follow.tail, ...move.tail], after: move.notes,
  });
  const camera = orbit(app.v);
  const slider = (m) => isSlider(m, ['stream', 'move']); // the target is the sliders' (this machine's slider modes)
  // the one owner of a press on the 3D view (pointer.js): Drag where the plate can be dragged, Disturb elsewhere
  const router = makeRouter(app.v.renderer.domElement, { tools: TOOLS, controls: camera.controls, canMove: () => slider(modeOf()) && !sendWhy(),
    why: () => (slider(modeOf()) ? sendWhy() : 'Drag edits the target in Stream or Move mode'), say: (m) => bar?.say(m) });
  router.onCancel(() => W.get('target').cancel()); // Escape: a pending Go is dropped, never sent (the target window's cancel)
  let pick = null; // build()'s own, late-bound: attachPick needs partView.show (showparts.js), whose callback reads pick only after it is attached
  const partView = showParts(app, { ghost: GHOST, onShow: () => pick?.sync(), options: [
    ...app.rig.legs.map((_, i) => [`legs/leg_${i}`, `leg ${i}`]), ['platform', 'moving plate'],
    ['frame', 'frame'], ['legs/*/drive', 'drives (motor + gearbox)']] });
  const script = scriptCard(link.send, gate, targetReason.lane(2, { visible: () => modeOf() === 'script' }), (n) => playback.enter(n));
  const sw = modeSwitch({ modes: has('mode') ? modeList(first) : [], onMode: (m) => setMode(m) }); // the host's modes, at the top of Pose control; none on a rig without the mode row
  const sim = (action, values = {}) => cmd.run(link.send, 'sim', action, values, (r) => refusals.refused(r)); // the simulated world's
  const catcher = makeCatch(app, { sim, desk, feed });
  const poseCtl = poseControl(desk, { sw, pose, script, dash: catcher.panel, slot: targetReason });
  const disturbs = makeDisturb(app, { send: link.send, desk, feed, router, gate }); // the world's hands: drag, rotate, hit (their gestures are the Disturb tool's)
  lib = libraryMenu(desk, registry);
  const pal = palette({ windows: { item: (id) => desk.tabs.item(id), open: (id) => desk.tabs.open(id) }, leave: () => playback?.exit() }); // Components (library.js); ⌘K (palette.js)
  document.body.append(pal.root);
  document.addEventListener('keydown', pal.shortcut);
  const { timeline, drives, camera: camPanel, sample } = instrumentsPanel(desk, app, feed, first, { machine: power, disturbs, catcher }); // panels/instruments.js
  pick = attachPick(app, router, { show: partView.show, shown: partView.shown });
  attachDrag(app, camera, router, { part: app.rig.platform, active: () => slider(modeOf()) && !sendWhy(), streaming: () => modeOf() === 'stream', pose: () => pose.pose(),
    // the drag streams every pointer pose itself, then follow(p, sent): sent, the host has it (target.js streams it
    // no more); not sent (paused), the page leads and a resume tells it; the walk along the wall is the host's
    onDrag: (p) => {
      pose.follow(p, modeOf() === 'stream' && stream(p));
    },
    // the drop: in Stream the host's walk decides where it ends (dropped: adopted, its walls asked then); in Move the target, settled
    onDrop: (p) => {
      if (modeOf() !== 'stream') {
        pose.set(p);
        return;
      }
      const sent = stream(p);
      pose.follow(p, sent);
      if (sent)
        target.armDrop(); // Stream: after a drop, the target becomes where the host's walk along the wall ended
    } });

  // the controls wait while the gate says why (each says it: title, chip, line); the router and the hint follow
  const lock = () => {
    for (const w of W.values())
    w.gate();
    router.sync();
    gate.changed();
  }; // every window's locks, in the registry's order (WINDOW_IDS)
  // the target's stream: paused, nothing is sent (state/targetController.js)
  const stream = (p) => target.stream(p);
  // the page's mode and its side effects on the windows (state/modeController.js; its table: tests/control_mode_controller.test.mjs)
  const modeCtl = createModeController({ store, sliderModes: ['stream', 'move'], fx: {
    knows: (m) => modesOf().includes(m) || m === 'idle', // the host's modes (hello); idle is the page's own fallback when the host lists none
    pick: (m) => poseCtl.select(m), moveShow: (on) => move.show(on), modeShow: (m) => catcher.show(m === 'balance'), // the Pitcher's window belongs to Balance
    machineReset: () => power.reset('…'), moveCancel: () => move.cancel(), scriptCancel: () => script.cancel(),
    sendMode: (m) => cmd.run(link.send, 'mode', null, { mode: m }, (r) => refusals.refused(r)), // the send begins its wait (inflight.js)
    hint: (m) => pose.hint(targetHint(m, sendWhy(m))), redraw: () => pose.redraw(), streaming: (on) => {
      pose.streaming(on);
      follow.show(on);
    },
    adoptEnter: (m) => target.enter(m), adoptDrop: () => target.drop(), idle: () => pose.idle(), leads: () => pose.leads(), retell: () => pose.retell() } });
  // m chosen here (send: tell the host) or on another page (shown only)
  // the host's machine was built anew (another ball on any page, a reset, a restart after a failure): nobody's target there
  const rebuilt = () => modeCtl.rebuilt();
  const setMode = (m, send = true) => modeCtl.set(m, send);

  both = juxtapose(app, { changed: () => refit(true) }); // the other machine beside this one, view only (View menu)
  bar = makeConsole({ extra: [both.toggle], machine: pill, lease: lease.root, tabs: lib.phone, palette: pal.button, gate,
    icons: icon, tools: TOOLS,
    help: HELP_TEXT, helpSummary: 'Help: mouse, keys, Disturb', themeKey: THEME_KEY,
    onGhost: (on) => ghost.visible(on && powered()),
    onRate: (k) => sim('timescale', { k }), // the session's: every page shows it (frames)
    feed, onReset: () => desk.reset(), show: partView.controls, pause: pause.button,
  });
  bar.tools(router); // ✥ Drag | ✋ Disturb: the tool of a press on the view
  const W = makeBinder(WINDOWS).bindAll({ // each window's contract (hwc/control/window/defineWindow.js'): gate (its locks), refused (its owned refusals; none: the Machine window)
    console: { status: { set: (t) => {
      if (t)
      bar.say(t);
    }, clear: () => {} }, gate: () => {
      lockModes(sw, gate.why);
      bar.lock(gate.why('mode') ?? store.get().held);
      poseCtl.readiness(store.get().ready, store.get().power);
    }, refused: consoleRefusal({ say: (t) => bar.say(t), alert: (t) => power.alert(t), pauseFailed: () => pause.failed() }) }, // a mode refusal: the Machine window only; a rate (timescale) refusal: the bar only (refusals.js consoleRefusal)
    pitcher: { status: catcher.card.status, gate: () => catcher.card.lock(gate.why('sim.drop')), refused: (t, a) => catcher.failed(t, a) }, power: { status: power.status, gate: () => power.gate(gate.why('power.enable'), gate.why('power.release')), refused: (t) => power.alert(t) },
    target: { status: poseCtl.status, gate: () => {
      pose.lock(modeOf() === 'stream' ? gate.why('stream') : null);
      move.gate(gate.why('move'));
      if (slider(modeOf()))
      pose.hint(targetHint(modeOf(), sendWhy()));
    }, refused: (t, a, re) => (re === 'move' ? move.failed(t) : /script/.test(re) ? script.failed(t) : pose.failed(t)), cancel: () => move.escape() },
    disturb: { status: disturbs.status, gate: () => {}, refused: (t) => disturbs.failed(t) },
    fan: { status: fan.status, gate: () => {}, refused: (t) => fan.refused(t) },
    recorder: { status: power.status, gate: () => {}, refused: (t) => recorder.refused(t) }, ...Object.fromEntries(['drives', 'tracking', 'camera', 'time'].map((id) => [id, { status: power.status, gate: () => {}, refused: (t) => power.alert(t) }])), // owns none: no refusal routes here (the registry); the contract requires the member, and it says on the Machine window, the one path
  });
  const refusals = makeRefusals({ windows: W, registry: WINDOWS, fallback: (t) => power.alert(t), mode: modeOf, shown: (id) => desk.tabs.isShown(id) }); // a closed owner's refusal is said on the Machine window too
  store.subscribe(gateFacts, () => lock()); // the gate's locks: when a fact it reads changes (not each frame)
  store.subscribe((s) => s.power, (p) => ghost.visible(p === ON && bar.ghost())); // the ghost follows the store's power: the one power the gate reads too
  ghost.visible(powered() && bar.ghost()); // subscribers fire on a change only: the seeded power is applied once here, or the ghost's default-visible root shows on a page opened unpowered
  document.body.append(pause.badge);
  viewCube(app.v, camera);
  desk.ready(); // bottom right
  const root = /** @type {HTMLElement} */ (document.querySelector('.desk'));
  const phone = phoneShell({ desk: root, bar: bar.root, onCover: () => refit(), groups: phoneGroups(PLAN), key: 'stewart.phone', over: () => [both?.strip] });
  const free = uncovered({ desk: root, band, onChange: () => refit(true) });
  // the machine where no window lies over it: a phone's sheets (phone.js), else the desk's windows and band (uncovered.js)
  refit = frameIn(app.v, () => phone.cover() ?? free.cover()); // refit is read by the callbacks above only

  // The page's per-host state, cleared in one place: when the line goes away (down) the lease and the power are the last session's, not
  // the next host's, and no window keeps a status line (a refusal, a thrown ValueError) from the old session (#245, #241). Each hello
  // then sets the lease and the power from its own message (the bus's lease and power steps), and the forget step clears the rest.
  const clearStatus = () => {
    for (const w of W.values())
    w.status.clear();
    script.forget();
  };
  const forgetHost = () => {
    playback?.exit();
    lease.forget();
    power.forget();
    recorder.forget();
    fan.forget();
    clearStatus();
    store.setLease(null);
    store.setPower(UNKNOWN);
  }; // (a recording is one hub's: it ends with the line)

  // ---- the windows' steps on the bus: each window's hello and frame fns, by name; the order and stages are the registry's (BUS, window/registry.js) ----
  const steps = {
    words: { hello: (m) => {
      setWords(m);
      sw.retitle('stream', `streaming: sliders streamed live (${show(words.f5Hz)} Hz)`);
      poseCtl.hello(m.modes);
    } },
    lead: { hello: (m) => lead.hello(m.you) },
    modes: { hello: (m) => {
      store.setReady(adoptHello(m));
    } }, // hello.modes: the host's registry (host/contract/modereg.py MODES); modesOf reads them from the store's hello
    verbs: { hello: (m) => {
      setVerbs(m.verbs);
      follow.hello();
    } }, // the verb rows: every card builds its messages from them (verbmsg.js); before the cards' hellos
    lease: { hello: (m) => {
      lease.hello(m);
      pill.hello(m);
      store.setLease(lease.view().lead);
    }, frame: (f) => {
      lease.frame(f);
      pill.frame(f);
      store.setLease(lease.view().lead);
    } },
    power: { hello: () => power.hello(), frame: (f) => {
      power.frame(f);
      store.setCalibrating(calibrating(f));
      store.setHeld(heldWords(holdOf(f)));
    } }, // host/safety/powerrules.py, host/served/recalibrate.py
    inflight: { frame: (f) => inflight.frame(f) }, // the commands the frame shows are confirmed before the windows read them
    pitcher: { hello: () => catcher.card.win.show(!!has('sim', 'drop')) }, // the Pitcher only where the hub has a simulated world
    tabs: { hello: (m) => desk.tabs.offer({ pitcher: has('sim', 'drop'), disturb: m.sim?.disturb }) }, // Components
    forget: { hello: () => {
      built.forget();
      refusals.forget();
      inflight.clear();
      clearStatus();
    } }, // a stopped session's alarm ends with the new one
    stage: { hello: (m) => {
      pose.home(m.home, m.space);
      timeline.home(m.home);
      timeline.limits(m.crank ?? null, m.restDeg);
    } },
    'sim-windows': { hello: (m) => {
      catcher.hello(m);
      disturbs.hello(m);
      drives.configure(m);
      camPanel.hello(m.kind);
      bar.configure(m.sim ?? null, m.kind);
      pause.hello(m.sim ?? null);
      fan.hello();
    } },
    gate: { // the power as the host says it is before the first frame; then the gate, the ball, the mode
      hello: (m) => {
        store.setPower(stateValue(m.power));
        store.setHello(m); // a session is a change: the locks follow (the gate's subscriber)
        const nextTop = m.sim?.plateTop ?? m.balance?.plateTop ?? null;
        if (nextTop !== plateTop) { // a new plant, or real machine's plate surface height for Balance rendering (#1225)
          ball?.dispose();
          plateTop = nextTop;
          ball = plateTop === null ? null : makeBall(app.v, app.rig, plateTop);
        }
        const want = modesOf().includes(m.mode) ? m.mode : 'idle';
        sw.show(want); // the host's: a page never picks one on connect
        modeCtl.hello(want); // the host may hold another mode than this page last chose: set it again
        move.hello(); // this page's Go, asked of the new one
      },
      frame: (f) => {
        store.setPower(stateOf(f));
      }, // a frame with no power state is 'unknown' (it locks the rows that need one), never 'on'
    },
    mode: { frame: (f) => { // a mode whose way in is being certified (host/safety/certify.py) is the one asked, not refused yet
      const m = inflight.askedValues('mode')?.mode ?? f.host.certifying?.mode ?? f.host.mode;
      if (modesOf().includes(m) && modeCtl.follow(m))
        sw.show(m);
    } }, // the ghost's visibility follows the store's power (the subscriber above), set by the gate frame step
    pause: { frame: (f) => {
      if (!f.sim)
        return;
      const was = pause.paused();
      bar.frame(f.k, f.sim.rtMax ?? null);
      pause.frame(f);
      if (was && !pause.paused())
        target.resumed(modeOf()); // the target again (a page that leads tells it), the walls asked meanwhile
    } },
    refusals: { frame: () => refusals.frame() },
    world: { frame: (f) => {
      if (f.sim && built.see(f))
      rebuilt();
    } },
    'sim-frames': { frame: (f) => {
      catcher.frame(f);
      disturbs.frame(f);
    } },
    kin: { frame: (f) => {
      const drawn = f.base.pose, joints = byLeg(f.q, app.rig.legs.length); // drawn as q says, no IK here (host/session/hostframe.py envelope)
      if (joints && (!shown || drawn.some((x, k) => Math.abs(x - shown.pose[k]) > 1e-6) || joints.some((q, i) => q.some((x, k) => x !== shown.joints[i][k])))) {
        app.kin.place(drawn, joints);
        shown = { pose: drawn, joints };
      }
    } },
    // the sliders' target from the host's frame (state/targetController.js frame: whose it is, a settled drop, the ghost); applied here
    adopt: { frame: (f) => {
      const d = target.frame(f.host, { mode: modeOf(), on: machineOn(f), current: pose.pose() });
      if (d.adopt)
        pose.adopt(d.adopt);
      if (d.settle)
        pose.adopt(d.settle);
      if (d.ghost)
        ghost.place(d.ghost[0], d.ghost[1]); // in Stream and Move the sliders are the target (adopted when the host's)
    } },
    ball: { frame: (f) => {
      const est = f.host.est?.ok && f.host.est.pos ? f.host.est : null;
      if (ball) {
        if (f.sim) {
          ball.set(f.sim.ball, f.sim.kind, f.sim.radius);
          ball.estimate(est, f.base.pose);
        } else if (est) {
          const bal = helloOf()?.balance ?? {};
          ball.setAtPlate(est.pos, f.base.pose, est.radius ?? bal.radius ?? 20, bal.kind ?? 'pingpong');
          ball.estimate(est, f.base.pose);
        } else {
          ball.set(null);
          ball.estimate(null, f.base.pose);
        }
      }
      camPanel.overlay(f.host.est?.px ? f.host.est : null);
    } },
    readouts: { frame: (f) => sample(f, f.host, goalOf(f.host, modeOf(), pose.pose()), modeOf(), helloOf(), pose.pose()) }, // the feed, then the instruments' numbers
    instruments: { frame: (f) => {
      recorder.update(f.host); // what the host records (host.recording)
      move.progress(f.host.move, certifyingOf(f, 'move')); // the Go's planning: the shared reader (proto/certifying.js)
      script.frame(f);
    } },
  };
  const bus = busFrom(BUS, steps); // the order and stages: BUS (window/registry.js)
  // a recording played in place (web/control/playback/): its frames go through the bus's view steps; the plate, the ball and the ghost are the recording's meanwhile
  playback = makePlayback({ bus, store, feed, schema: 'sp2.playframes/1', origin: () => hubTarget.origin(), say: (t) => power.alert(t),
    hooks: { enter: () => {
      ghost.visible(false);
      ball?.set(null);
    }, exit: () => {
      shown = null;
      ghost.visible(powered() && bar.ghost());
    } } });
  document.body.append(playback.bar.root);
  store.subscribe((s) => s.playback, (n) => recorder.playing(n)); // the Recorder's row says which run plays
  // while a recording plays only it is on the page (playback.css; the desk's windows that draw it): what shows the machine now steps aside. A machine under
  // power keeps its window, and its E-stop
  store.subscribe(replaying, (v) => {
    if (v)
      document.body.dataset.replaying = v; else
      delete document.body.dataset.replaying;
    desk.only(v && ((id) => !!layoutOf(id)?.recorded || (v === 'powered' && id === 'power')));
  });
  let deep = new URLSearchParams(globalThis.location?.search ?? '').get('play'); // web/control.html?play=NAME: opens playing it (the data view's Play)

  return {
    hello: (m) => {
      bus.hello(m);
      both.hello(m);
      recorder.refresh();
      if (deep) {
      const n = deep;
      deep = null;
      playback.enter(n);
    }
    }, // every (re)connect: the session may be new, or another page's; the runs' catalogue is asked with it
    frame: (f) => {
      bus.frame(f);
      both.frame(f);
    },
    linkUp: () => store.setLink(true), // the line is back (start.js): the gate's locks follow
    planned: (p) => move.planned(p), // this page's Go
    jobs: (m) => {
      inflight.reply('job');
      move.record(m.data);
    }, // the record of this page's Go
    ranges: (r) => pose.ranges(r), // this page's sliders' walls
    readiness: (r) => {
      store.setReady(newer(store.get().ready, r));
    }, // the modes that may run, anew (a reply carries `to`: the hub delivers it only to that page, hwc/serve/app.py:123, merged the same way; the broadcast push has none)
    other: (m) => { // this machine's own message types
      if (m.type === 'throw')
        catcher.thrown(m.throw); // any page's throw, with the host's arc
      else if (m.type === 'preview')
        catcher.preview(m.throw); // this page's aim
      else if (m.type === 'cal' || m.type === 'calrun')
        inflight.reply(`${m.type}.${m.action}`); // a calibration verb's reply: how the job goes is in the frames
    },
    ended: (m) => script.ended(m), // the run this page asked says how it ended
    recorded: (m) => {
      recorder.recorded();
      script.recorded(m.name);
    }, // every page: the file is written, its row is in the Recorder's list; the run this page asked can be watched
    runs: (m) => {
      recorder.runs(m);
      script.routines(m.routines);
    }, // the recorded runs' catalogue, and the saved routines the Script card picks from
    refused: (r) => refusals.refused(r), // one of this page's commands, by its type (refusals.js)
    fan: (m) => fan.reply(m), // the fan's or lamp's state as the G474 answered this page (panels/fan.js)
    error(e) { // the session's or the world's: every page
      log('host', e.message);
      power.alert(errorWords(e), !!e.fatal);
      if (typeof e.record === 'string')
        script.unwritten(e.record);
      if (e.restarted)
        built.restarted(); // its first frame is the new machine's: rebuilt()
    },
    down: (m) => {
      forgetHost();
      power.reset('offline');
      if (!power.sticky())
        power.alert(m, true);
      store.setLink(false);
    },
  };
}

