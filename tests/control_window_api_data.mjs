// The control page's window API, as it is now (Phase 0b: a snapshot, no behaviour). Three kinds of data, all hand-maintained:
// SNAPSHOT: the members each factory returns (name:kind, sorted), read by control_window_api.test.mjs from the real builders;
// MAIN_LOCK / MAIN_BUS: how web/control/main.js reaches those windows, with file:line and a text the test finds on that line.
// A change to any of them fails the test: update the data consciously (Phase 4 replaces these with defineWindow's contract).
// Desk windows (the win from desk.add) are stubs in the builder: a path through one (card.win.show) is checked as a
// function only, and is marked `desk` here.

// ---- members of each window: the factory's returned object (kinds: function | object | value) ----
export const SNAPSHOT = {
  nowPanel: ['alert:function', 'reset:function', 'sticky:function', 'update:function'],
  powerCard: ['failed:function', 'frame:function', 'gate:function', 'hello:function', 'root:object'],
  legsPanel: ['card:object', 'frame:function', 'hello:function'],
  movePanel: ['cancel:function', 'decision:function', 'escape:function', 'failed:function', 'gate:function', 'notes:object', 'planned:function', 'progress:function', 'show:function', 'tail:object', 'verdict:function'],
  posePanel: ['adopt:function', 'ask:function', 'decided:function', 'end:object', 'failed:function', 'follow:function', 'hint:function', 'home:function', 'idle:function', 'leads:function', 'lock:function', 'pose:function', 'ranges:function', 'redraw:function', 'retell:function', 'root:object', 'set:function', 'streaming:function'],
  inspectPanel: ['check:function', 'clear:function', 'collide:object', 'onPose:function', 'onSettle:function', 'show:function', 'showControls:object', 'shown:function'],
  scriptCard: ['cancel:function', 'configure:function', 'failed:function', 'frame:function', 'mini:object', 'root:object'],
  modeSwitch: ['lock:function', 'retitle:function', 'root:object', 'show:function'],
  poseControl: ['hello:function', 'readiness:function', 'select:function', 'window:object'],
  makeCatch: ['ball:function', 'card:object', 'failed:function', 'frame:function', 'hello:function', 'preview:function', 'show:function', 'status:function', 'thrown:function'],
  makeDisturb: ['failed:function', 'frame:function', 'hello:function', 'sample:function', 'stopAll:function'],
  shadowTwin: ['frame:function', 'hello:function', 'sample:function'],
  calibratePanel: ['active:function', 'hello:function', 'reply:function'],
  libraryMenu: ['fab:object', 'phone:object', 'pop:object'],
  palette: ['button:object', 'close:function', 'isOpen:function', 'open:function', 'root:object', 'shortcut:function'],
  instrumentsPanel: ['drives:object', 'sample:function', 'timeline:object'],
  timelinePanel: ['home:function', 'limits:function', 'update:function'],
  trackingPanel: ['update:function'],
  drivesPanel: ['configure:function', 'update:function'],
  cameraPanel: ['update:function'],
  makeLease: ['frame:function', 'hello:function', 'renew:function', 'root:object', 'view:function'],
  machinePill: ['frame:function', 'head:object', 'hello:function', 'kind:function', 'link:object'],
  pauseControl: ['badge:object', 'button:object', 'failed:function', 'frame:function', 'hello:function', 'paused:function'],
  makeConsole: ['configure:function', 'failedRate:function', 'frame:function', 'ghost:function', 'loads:function', 'lock:function', 'root:object', 'say:function', 'tools:function'],
  makeBall: ['dispose:function', 'estimate:function', 'set:function', 'showEstimate:function'],
  makeDesk: ['add:function', 'dispose:function', 'ready:function', 'reset:function'],
  // nested: makeCatch.card (the Pitcher card, main.js:138, 209); its win is a desk window (stub)
  "makeCatch.card": ["configure:function", "failed:function", "frame:function", "lock:function", "preview:function", "win:object"],
};

// ---- main.js lock() (lines 135-144): the calls that make each window's controls wait; method names differ by window ----
// `win` is the SNAPSHOT key, `path` the member (dots for a nested object). `win: null`: not one of the factory windows.
export const MAIN_LOCK = [
  { file: 'main.js', line: 137, text: 'lockModes(sw', win: 'modeSwitch', path: 'lock', note: 'through modebar.js:19 (bar.lock)' },
  { file: 'main.js', line: 137, text: 'bar.lock(whyNot', win: 'makeConsole', path: 'lock' },
  { file: 'main.js', line: 137, text: 'poseCtl.readiness(ready)', win: 'poseControl', path: 'readiness' },
  { file: 'main.js', line: 138, text: 'catcher.card.lock(', win: 'makeCatch', path: 'card.lock' },
  { file: 'main.js', line: 139, text: 'power.gate(', win: 'powerCard', path: 'gate' },
  { file: 'main.js', line: 140, text: 'pose.lock(', win: 'posePanel', path: 'lock' },
  { file: 'main.js', line: 141, text: 'move.gate(', win: 'movePanel', path: 'gate' },
  { file: 'main.js', line: 142, text: 'pose.hint(', win: 'posePanel', path: 'hint', note: 'the Target line; also main.js:173' },
];

// ---- main.js bus.add registrations (lines 202-268): what each window does on a hello (stage) and on a frame ----
// calls: {line, text, win, path} (+ desk: true for a desk stub, win: null for a non-factory object). A reg may be entered twice (gate).
export const MAIN_BUS = [
  { reg: 'reload', line: 202, hello: [{ line: 202, text: 'reload.hello(', win: null, note: 'rebuilt.js reloadPrompt' }] },
  { reg: 'words', line: 203, hello: [
    { line: 203, text: 'sw.retitle(', win: 'modeSwitch', path: 'retitle' }, { line: 203, text: 'poseCtl.hello(', win: 'poseControl', path: 'hello' }] },
  { reg: 'lead', line: 204, hello: [{ line: 204, text: 'lead.hello(', win: null, note: 'sync.js leader' }] },
  { reg: 'modes', line: 205, hello: [] },
  { reg: 'verbs', line: 206, hello: [{ line: 206, text: 'setVerbs(', win: null, note: 'verbmsg.js' }] },
  { reg: 'lease', line: 207, hello: [
    { line: 207, text: 'lease.hello(', win: 'makeLease', path: 'hello' }, { line: 207, text: 'pill.hello(', win: 'machinePill', path: 'hello' }],
    frame: [{ line: 207, text: 'lease.frame(', win: 'makeLease', path: 'frame' }, { line: 207, text: 'pill.frame(', win: 'machinePill', path: 'frame' },
      { line: 207, text: 'legs.frame(', win: 'legsPanel', path: 'frame' }] },
  { reg: 'power', line: 208, hello: [{ line: 208, text: 'power.hello(', win: 'powerCard', path: 'hello' }],
    frame: [{ line: 208, text: 'power.frame(', win: 'powerCard', path: 'frame' }] },
  { reg: 'pitcher', line: 209, hello: [{ line: 209, text: 'catcher.card.win.show(', win: 'makeCatch', path: 'card.win.show', desk: true }] },
  { reg: 'tabs', line: 210, hello: [{ line: 210, text: 'desk.tabs.offer(', win: null, note: 'library.js tabs' }] },
  { reg: 'forget', line: 211, hello: [
    { line: 211, text: 'built.forget(', win: null }, { line: 211, text: 'refusals.forget(', win: null, note: 'refusals.js' },
    { line: 211, text: 'modeAsked.clear(', win: null }, { line: 211, text: 'now.alert(', win: 'nowPanel', path: 'alert' }] },
  { reg: 'stage', line: 212, hello: [
    { line: 212, text: 'script.configure(', win: 'scriptCard', path: 'configure' }, { line: 212, text: 'pose.home(', win: 'posePanel', path: 'home' },
    { line: 212, text: 'timeline.home(', win: 'timelinePanel', path: 'home' }, { line: 212, text: 'timeline.limits(', win: 'timelinePanel', path: 'limits' },
    { line: 212, text: 'legs.hello(', win: 'legsPanel', path: 'hello' }] },
  { reg: 'sim-windows', line: 213, hello: [
    { line: 213, text: 'catcher.hello(', win: 'makeCatch', path: 'hello' }, { line: 213, text: 'shadow.hello(', win: 'shadowTwin', path: 'hello' },
    { line: 213, text: 'calib.hello(', win: 'calibratePanel', path: 'hello' }, { line: 213, text: 'disturbs.hello(', win: 'makeDisturb', path: 'hello' },
    { line: 213, text: 'drives.configure(', win: 'drivesPanel', path: 'configure' }, { line: 213, text: 'bar.configure(', win: 'makeConsole', path: 'configure' },
    { line: 213, text: 'pause.hello(', win: 'pauseControl', path: 'hello' }] },
  { reg: 'gate', line: 214, hello: [
    { line: 216, text: 'lock();', win: 'chain', path: 'lock()', note: 'the lock() chain above' },
    { line: 222, text: 'sw.show(want)', win: 'modeSwitch', path: 'show' },
    { line: 224, text: 'setMode(want, false)', win: 'chain', path: 'setMode()', note: 'the setMode chain below' }] },
  { reg: 'mode', line: 226, frame: [
    { line: 229, text: 'sw.show(m)', win: 'modeSwitch', path: 'show' }, { line: 229, text: 'setMode(m, false)', win: 'chain', path: 'setMode()' }] },
  { reg: 'pause', line: 231, frame: [
    { line: 234, text: 'bar.frame(', win: 'makeConsole', path: 'frame' }, { line: 235, text: 'pause.frame(', win: 'pauseControl', path: 'frame' },
    { line: 237, text: 'pose.retell(', win: 'posePanel', path: 'retell' }, { line: 238, text: 'pose.ask(', win: 'posePanel', path: 'ask' }] },
  { reg: 'gate', line: 241, frame: [{ line: 241, text: 'lock();', win: 'chain', path: 'lock()' }] },
  { reg: 'refusals', line: 242, frame: [{ line: 242, text: 'refusals.frame(', win: null, note: 'refusals.js' }] },
  { reg: 'world', line: 243, frame: [{ line: 243, text: 'built.see(', win: null }, { line: 243, text: 'rebuilt()', win: 'chain', path: 'setMode()', note: 'rebuilt() -> pose.retell/adopt.enter' }] },
  { reg: 'sim-frames', line: 244, frame: [
    { line: 244, text: 'catcher.frame(', win: 'makeCatch', path: 'frame' }, { line: 244, text: 'shadow.frame(', win: 'shadowTwin', path: 'frame' },
    { line: 244, text: 'disturbs.frame(', win: 'makeDisturb', path: 'frame' }] },
  { reg: 'kin', line: 245, frame: [{ line: 248, text: 'app.kin.place(', win: null, note: 'the 3D kinematics, no window' }] },
  { reg: 'adopt', line: 252, frame: [
    { line: 258, text: 'pose.adopt(took)', win: 'posePanel', path: 'adopt' }, { line: 260, text: 'pose.adopt(settled)', win: 'posePanel', path: 'adopt' },
    { line: 261, text: 'ghost.place(', win: null, note: 'ghost.js' }] },
  { reg: 'ball', line: 263, frame: [
    { line: 263, text: 'ball.set(', win: 'makeBall', path: 'set' }, { line: 263, text: 'ball.estimate(', win: 'makeBall', path: 'estimate' }] },
  { reg: 'instruments', line: 264, frame: [
    { line: 266, text: 'sample(f, host', win: 'instrumentsPanel', path: 'sample' },
    { line: 25, file: 'panels/instruments.js', text: 'now.update(', win: 'nowPanel', path: 'update' },
    { line: 27, file: 'panels/instruments.js', text: 'timeline.update(', win: 'timelinePanel', path: 'update' },
    { line: 28, file: 'panels/instruments.js', text: 'drives.update(', win: 'drivesPanel', path: 'update' },
    { line: 29, file: 'panels/instruments.js', text: 'tracking.update(', win: 'trackingPanel', path: 'update' },
    { line: 30, file: 'panels/instruments.js', text: 'eye.update(', win: 'cameraPanel', path: 'update' },
    { line: 267, text: 'move.progress(', win: 'movePanel', path: 'progress' }, { line: 268, text: 'script.frame(', win: 'scriptCard', path: 'frame' }] },
];

// ---- the setMode() chain (main.js:159-182): what a mode change reaches on the windows; the collision card (main.js:164) is a raw desk window ----
export const MAIN_SETMODE = [
  { line: 164, text: 'collision.show(', win: null, note: 'desk window (main.js:109), not a factory' },
  { line: 165, text: 'move.show(', win: 'movePanel', path: 'show' }, { line: 166, text: 'catcher.show(', win: 'makeCatch', path: 'show' },
  { line: 167, text: 'now.reset(', win: 'nowPanel', path: 'reset' }, { line: 168, text: 'move.cancel(', win: 'movePanel', path: 'cancel' },
  { line: 169, text: 'script.cancel(', win: 'scriptCard', path: 'cancel' }, { line: 170, text: 'inspect.clear(', win: 'inspectPanel', path: 'clear' },
  { line: 173, text: 'pose.hint(', win: 'posePanel', path: 'hint' }, { line: 174, text: 'pose.redraw(', win: 'posePanel', path: 'redraw' },
  { line: 175, text: 'pose.streaming(', win: 'posePanel', path: 'streaming' }, { line: 178, text: 'pose.idle(', win: 'posePanel', path: 'idle' },
  { line: 179, text: 'pose.streaming(false)', win: 'posePanel', path: 'streaming' },
];
