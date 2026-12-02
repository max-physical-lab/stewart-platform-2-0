// The data of control_window_api.test.mjs (Phase 0b, pinned, no behaviour). Generated once from build() and reviewed; each table is
// the reference the test compares with, so a change to any of them is a change to the page's window API and goes in the same commit.
// SNAPSHOT: each object build() leaves (and each nested object main.js reaches): its members, own and inherited, with their kinds.
// API: the object build() returns, in its order. UNITS: build()'s units in source order (see control_window_reach.mjs); a bus.add unit
// lists its stages and the calls of each. DESK, DESK_TABS, DESK_WIN: the members of the desk, of desk.tabs and of a desk window.
// EVENTS: the event types the page's listeners are registered for. CONSUMERS, CONSUMER_WINDOWS: the window objects other modules are
// handed, and the members those modules call on them (see control_window_api.test.mjs).

// ---- members of each object build() makes (name:kind, sorted) ----
export const SNAPSHOT = {
  'adopt': ['drop:function', 'enter:function', 'see:function', 'sent:function'],
  'bar': ['configure:function', 'frame:function', 'ghost:function', 'loads:function', 'lock:function', 'root:object', 'say:function', 'tools:function'],
  'built': ['forget:function', 'restarted:function', 'see:function'],
  'bus': ['add:function', 'frame:function', 'hello:function'],
  'calib': ['active:function', 'hello:function', 'refused:function', 'reply:function'],
  'camera': ['aim:function', 'controls:object', 'focus:function', 'home:function', 'look:function', 'now:function', 'stop:function', 'turning:function'],
  'catcher': ['ball:function', 'card:object', 'failed:function', 'frame:function', 'hello:function', 'preview:function', 'show:function', 'status:function', 'thrown:function'],
  'collision': ['body:object', 'root:object', 'show:function', 'size:function'],
  'desk': ['add:function', 'dispose:function', 'ready:function', 'reset:function', 'tabs:object'],
  'disturbs': ['failed:function', 'frame:function', 'hello:function', 'sample:function', 'stopAll:function'],
  'drives': ['configure:function', 'update:function'],
  'dropped': ['arm:function', 'cancel:function', 'see:function'],
  'gate': ['changed:function', 'facts:function', 'on:function', 'subscribers:function', 'why:function'],
  'feed': ['add:function', 'clear:function', 'hist:object', 'onSpan:function', 'push:function', 'redraw:function', 'remove:function', 'setSpan:function', 'span:function'],
  'ghost': ['alpha:function', 'place:function', 'show:function', 'shown:function', 'visible:function'],
  'hubs': ['paint:function', 'root:object'],
  'inspect': ['check:function', 'clear:function', 'collide:object', 'onPose:function', 'onSettle:function', 'show:function', 'showControls:object', 'shown:function'],
  'lead': ['hello:function', 'leads:function', 'sent:function'],
  'lease': ['frame:function', 'hello:function', 'renew:function', 'root:object', 'view:function'],
  'legs': ['card:object', 'frame:function', 'hello:function'],
  'lib': ['fab:object', 'phone:object', 'pop:object'],
  'move': ['cancel:function', 'decision:function', 'escape:function', 'failed:function', 'gate:function', 'notes:object', 'planned:function', 'progress:function', 'show:function', 'tail:object', 'verdict:function'],
  'now': ['alert:function', 'reset:function', 'sticky:function', 'update:function'],
  'pause': ['badge:object', 'button:object', 'failed:function', 'frame:function', 'hello:function', 'paused:function'],
  'pal': ['button:object', 'close:function', 'isOpen:function', 'open:function', 'root:object', 'shortcut:function'],
  'phone': ['cover:function'],
  'pick': ['close:function', 'sync:function'],
  'pill': ['frame:function', 'head:object', 'hello:function', 'kind:function', 'link:object'],
  'pose': ['adopt:function', 'ask:function', 'decided:function', 'end:object', 'failed:function', 'follow:function', 'hint:function', 'home:function', 'idle:function', 'leads:function', 'lock:function', 'pose:function', 'ranges:function', 'redraw:function', 'retell:function', 'root:object', 'set:function', 'streaming:function'],
  'poseCtl': ['hello:function', 'readiness:function', 'select:function', 'window:object'],
  'power': ['failed:function', 'frame:function', 'gate:function', 'hello:function', 'root:object'],
  'ready': [],
  'refusals': ['forget:function', 'frame:function', 'refused:function'],
  'reload': ['hello:function', 'root:object'],
  'router': ['add:function', 'busy:function', 'cancel:function', 'onCancel:function', 'onTool:function', 'reason:function', 'sync:function', 'tap:function', 'tool:function', 'use:function'],
  'script': ['cancel:function', 'configure:function', 'failed:function', 'frame:function', 'mini:object', 'root:object'],
  'shadow': ['frame:function', 'hello:function', 'refused:function', 'sample:function'],
  'sw': ['lock:function', 'retitle:function', 'root:object', 'show:function'],
  'timeline': ['home:function', 'limits:function', 'update:function'],
  'wanted': ['mark:function', 'take:function'],
  'catcher.card': ['configure:function', 'failed:function', 'frame:function', 'lock:function', 'preview:function', 'win:object'],
  'catcher.card.win': ['body:object', 'root:object', 'show:function', 'size:function'],
};

// ---- the object build() returns (main.js:271-288), in order: start.js calls each ----
// the top-level names of build() that are data, not windows (not snapshotted)
// top-level names of build() that are not windows: data, and functions (sample: instruments.js's). twin and ball are null here (the Both
// view and a plant are off); the test reads their objects through its aliases (control_window_api.test.mjs ALIAS), not through SNAPSHOT.
export const NOT_WINDOWS = ['F', 'P', 'h', 'modes', 'sample', 'twin', 'ball', 'mode', 'plateTop', 'shown', 'powered', 'off', 'powerState', 'W']; // W: the bound windows (window/defineWindow.js: the contract test reads them)

export const API = ['hello', 'frame', 'planned', 'ranges', 'thrown', 'preview', 'readiness', 'cal', 'trial', 'recorded', 'refused', 'error', 'down', 'lock'];

// ---- build()'s units in source order: a plain unit's calls, a bus.add unit's stages and each stage's calls ----
export const UNITS = {
  'build': [
    'twinBeside',
    'widenView',
    'twin.intent',
    'makeGhost',
    'makeGhost',
    'makeFeed',
    'hubSwitch',
    'library',
    'makeDesk',
    'document.querySelector',
    'leader',
    'adopter',
    'paused',
    'machine',
    'createGate',
    'link.up',
    'pause.paused',
    'lease.view',
    'makeLease',
    'refusals.refused',
    'machinePill',
    'pauseControl',
    'sim',
    'router.busy',
    'link.up',
    'lock',
    'nowPanel',
    'powerCard',
    'legsPanel',
    'movePanel',
    'lead.sent',
    'adopt.sent',
    'cmd.run',
    'refusals.refused',
    'pose.pose',
    'inspect.check',
    'pose.decided',
    'posePanel',
    'ask',
    'ghost.show',
    'inspect.onPose',
    'stream',
    'move.decision',
    'slider',
    'inspect.onSettle',
    'askRanges',
    'slider',
    'link.up',
    'has',
    'pause.paused',
    'refusals.refused',
    'orbit',
    'makeRouter',
    'slider',
    'sendWhy',
    'slider',
    'sendWhy',
    'bar.say',
    'router.onCancel',
    'W.get',
    'inspectPanel',
    'move.verdict',
    'pick.sync',
    'scriptCard',
    'modeSwitch',
    'modeList',
    'setMode',
    'poseControl',
    'desk.add',
    'makeCatch',
    'makeDisturb',
    'bar.loads',
    'shadowTwin',
    'calibratePanel',
    'libraryMenu',
    'palette',
    'document.body.append',
    'document.addEventListener',
    'instrumentsPanel',
    'attachPick',
    'settler',
    'attachDrag',
    'slider',
    'sendWhy',
    'pose.pose',
    'pose.follow',
    'stream',
    'pose.set',
    'stream',
    'pose.follow',
    'dropped.arm',
    'makeConsole',
    'ghost.visible',
    'sim',
    'desk.reset',
    'disturbs.stopAll',
    'bar.tools',
    'bindAll',
    'lockModes',
    'bar.lock',
    'gate.why',
    'poseCtl.readiness',
    'bar.say',
    'now.alert',
    'bar.say',
    'pause.failed',
    'catcher.card.lock',
    'gate.why',
    'catcher.failed',
    'power.gate',
    'gate.why',
    'gate.why',
    'power.failed',
    'pose.lock',
    'gate.why',
    'move.gate',
    'gate.why',
    'slider',
    'pose.hint',
    'targetHint',
    'sendWhy',
    'move.failed',
    'script.failed',
    'pose.failed',
    'move.escape',
    'disturbs.failed',
    'shadow.refused',
    'calib.refused',
    'now.alert',
    'makeRefusals',
    'now.alert',
    'reloadPrompt',
    'document.body.append',
    'viewCube',
    'desk.ready',
    'phoneShell',
    'document.querySelector',
    'refit',
    'frameIn',
    'makeBus',
  ],
  'sendWhy': ['gate.why'],
  'slider': [],
  'sim': ['cmd.run', 'refusals.refused'],
  'calOn': ['calib.active', 'desk.tabs.isAway', 'desk.tabs.onChange', 'calOn'],
  'lock': ['W.get', 'router.sync', 'gate.changed'],
  'stream': ['pause.paused', 'dropped.cancel', 'lead.sent', 'adopt.sent', 'cmd.run', 'refusals.refused'],
  'rebuilt': ['pose.leads', 'pose.retell', 'adopt.enter'],
  'setMode': ['poseCtl.select', 'collision.show', 'slider', 'move.show', 'catcher.show', 'now.reset', 'move.cancel', 'script.cancel', 'slider', 'inspect.clear', 'cmd.run', 'refusals.refused', 'slider', 'pose.hint', 'targetHint', 'sendWhy', 'pose.redraw', 'pose.streaming', 'adopt.enter', 'pose.idle', 'pose.streaming', 'adopt.drop'],
  'refit': [],
  'isOn': [],
  'bus:reload': { calls: {
    hello: ['reload.hello'],
  } },
  'bus:words': { calls: {
    hello: ['setWords', 'sw.retitle', 'show', 'poseCtl.hello'],
  } },
  'bus:lead': { calls: {
    hello: ['lead.hello'],
  } },
  'bus:modes': { calls: {
    hello: ['modeNames', 'adoptHello'],
  } },
  'bus:verbs': { calls: {
    hello: ['setVerbs'],
  } },
  'bus:lease': { calls: {
    hello: ['lease.hello', 'pill.hello'],
    frame: ['lease.frame', 'pill.frame', 'legs.frame'],
  } },
  'bus:power': { calls: {
    hello: ['power.hello'],
    frame: ['power.frame'],
  } },
  'bus:inflight': { calls: {
    frame: ['inflight.frame'],
  } },
  'bus:pitcher': { calls: {
    hello: ['catcher.card.win.show', 'has'],
  } },
  'bus:tabs': { calls: {
    hello: ['desk.tabs.offer', 'has'],
  } },
  'bus:forget': { calls: {
    hello: ['built.forget', 'refusals.forget', 'inflight.clear', 'now.alert'],
  } },
  'bus:stage': { calls: {
    hello: ['script.configure', 'pose.home', 'timeline.home', 'timeline.limits', 'legs.hello'],
  } },
  'bus:sim-windows': { calls: {
    hello: ['catcher.hello', 'shadow.hello', 'calib.hello', 'disturbs.hello', 'drives.configure', 'bar.configure', 'pause.hello'],
  } },
  'bus:gate': { calls: {
    hello: ['lock', 'ball.dispose', 'makeBall', 'modes.includes', 'sw.show', 'setMode'],
  } },
  'bus:mode': { calls: {
    frame: ['inflight.askedValues', 'isOn', 'ghost.visible', 'bar.ghost', 'modes.includes', 'sw.show', 'setMode'],
  } },
  'bus:pause': { calls: {
    frame: ['pause.paused', 'bar.frame', 'pause.frame', 'pause.paused', 'pose.retell', 'wanted.take', 'pose.ask'],
  } },
  'bus:gate#2': { calls: {
    frame: ['lock'],
  } },
  'bus:refusals': { calls: {
    frame: ['refusals.frame'],
  } },
  'bus:world': { calls: {
    frame: ['built.see', 'rebuilt'],
  } },
  'bus:sim-frames': { calls: {
    frame: ['catcher.frame', 'shadow.frame', 'disturbs.frame'],
  } },
  'bus:kin': { calls: {
    frame: ['byLeg', 'drawn.some', 'Math.abs', 'joints.some', 'q.some', 'app.kin.place'],
  } },
  'bus:adopt': { calls: {
    frame: ['isOn', 'slider', 'lead.leads', 'slider', 'adopt.see', 'pose.adopt', 'dropped.see', 'settled.some', 'Math.abs', 'pose.pose', 'pose.adopt', 'slider', 'ghost.place'],
  } },
  'bus:ball': { calls: {
    frame: ['ball.set', 'ball.estimate'],
  } },
  'bus:instruments': { calls: {
    frame: ['sample', 'slider', 'pose.pose', 'move.progress', 'certifyingOf', 'script.frame'], // certifyingOf: the Go's planning read through the shared reader (proto/certifying.js)
  } },
  'return': ['bus.hello', 'bus.frame', 'move.planned', 'pose.ranges', 'catcher.thrown', 'catcher.preview', 'newer', 'lock', 'calib.reply', 'now.alert', 'now.alert', 'refusals.refused', 'now.alert', 'built.restarted', 'now.reset', 'now.sticky', 'now.alert', 'lock'],
};

// ---- the desk (win/desk.js through library.js), its tabs, and a desk window ----
export const DESK = ['add', 'dispose', 'ready', 'reset', 'tabs'];
export const DESK_TABS = ['away', 'isAway', 'item', 'offer', 'onChange'];
export const DESK_WIN = ['body', 'root', 'show', 'size'];

// ---- the event types the page's listeners are registered for (document, elements and window), sorted: a misspelt type is a new one ----
export const EVENTS = ['blur', 'change', 'click', 'contextmenu', 'dblclick', 'input', 'keydown', 'keyup', 'lostpointercapture', 'mousedown',
  'pointercancel', 'pointerdown', 'pointerenter', 'pointerleave', 'pointermove', 'pointerup', 'resize', 'visibilitychange', 'wheel'];

// ---- window objects that other modules are handed, and the members those modules call on them. CONSUMERS: the module, the name it
// gives the window (recv), the window's pinned members (CONSUMER_WINDOWS, built by its factory on a stub desk) ----
export const CONSUMERS = [{ file: 'compare/shadow.js', recv: 'cmp', window: 'compare' }];
export const CONSUMER_WINDOWS = { compare: ['configure:function', 'frame:function', 'sample:function', 'refused:function'] };
