// The control page's module graph, checked by `npm run lint` (tools/lint.sh): no import cycle under web/control, no window folder
// importing another window folder, and no support folder importing a window. A plain config for the depcruise CLI (the CLI validates
// its schema and clones the config, so the agent-page rule in .dependency-cruiser.cjs, which takes the kit alias, is checked by
// tests/web_reach.test.mjs instead).
const fs = require('fs');
const path = require('path');

// Every folder under web/control is one of two kinds, listed here once. A WINDOW folder is one window's code: it imports no other window.
// A SUPPORT folder is code the windows share: it imports no window. A folder in neither list (or a listed one that is gone) makes this
// config refuse to load, so `npm run lint` fails until a new folder is classified.
const WINDOWS = ['bench', 'calibrate', 'catch', 'console', 'disturb', 'panels', 'power', 'script', 'win']; // `script` is the routines page's folder (web/script.html, a second entry point): it imports no other window, none imports it
const SUPPORT = {
  chart: 'drawings: the timeline and the leg bars (chart/legbars.js), shared by Tracking and Compare',
  gate: 'the page\'s one gate and its power vocabulary (gate.js, powerstate.js, bind.js)',
  notice: 'the feedback lines (say, lock, refusal) every window draws with',
  playback: 'a recording played in place: its frame feed, its bar and its entry (playback/frames.js, bar.js, index.js)',
  proto: 'the command path: the confirmation table, the in-flight store, the command builder',
  state: 'the page\'s shared state and its controllers (pageState, mode and target controllers)',
  window: 'the window contract: defineWindow, the registry, the owner index',
};
const SUPPORT_DIRS = Object.keys(SUPPORT);

// A window's import of another window, allowed by a reason. One entry: the file, the window folder it may import (a folder, not a file).
const WINDOW_EXCEPTIONS = [
  {
    from: 'web/control/panels/legs.js', to: 'bench',
    why: 'the Legs panel is the bench\'s command path (legRows, moveCmd, startCmd, pauseCmd, runText live in bench/legs.js); the one shared piece is not yet in a support folder',
  },
];

const dirs = fs.readdirSync(path.join(__dirname, 'web/control'), { withFileTypes: true }).filter((d) => d.isDirectory()).map((d) => d.name);
const unclassified = dirs.filter((d) => !WINDOWS.includes(d) && !SUPPORT_DIRS.includes(d));
const stale = [...WINDOWS, ...SUPPORT_DIRS].filter((d) => !dirs.includes(d));
if (unclassified.length || stale.length) {
  throw new Error(`web/control folders are not classified: unclassified [${unclassified.join(', ')}], listed but absent [${stale.join(', ')}]. `
    + 'Add each folder to WINDOWS or SUPPORT in .dependency-cruiser.control.cjs.');
}

const esc = (s) => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
const exemptFrom = `^(${WINDOW_EXCEPTIONS.map((e) => esc(e.from)).join('|')})$`;
const windowRules = WINDOWS.map((w) => ({
  name: `no-cross-window-${w}`,
  comment: `window folder ${w}/ must not import another window folder: move shared code to a support folder (${SUPPORT_DIRS.join('/, ')}/)`,
  severity: 'error',
  from: { path: `^web/control/${w}/`, pathNot: exemptFrom },
  to: { path: `^web/control/(?!${w}/)(${WINDOWS.join('|')})/` },
}));
const exceptionRules = WINDOW_EXCEPTIONS.map((e) => ({
  name: `window-exception-${e.from.replace(/[^a-z]+/g, '-')}`,
  comment: `${e.from} may import the window folder ${e.to}/ only: ${e.why}`,
  severity: 'error',
  from: { path: `^${esc(e.from)}$` },
  to: { path: `^web/control/(?!${e.to}/)(${WINDOWS.join('|')})/` },
}));

module.exports = {
  forbidden: [
    {
      name: 'no-cycles-in-control',
      comment: 'a cycle makes two modules load each other: one of them takes the value from the other module that it needs (status <-> power was one)',
      severity: 'error',
      from: { path: '^web/control/' },
      to: { circular: true },
    },
    ...windowRules,
    ...exceptionRules,
    {
      name: 'no-support-imports-window',
      comment: `a support folder (${SUPPORT_DIRS.join(', ')}) is shared by the windows, so it must not import a window folder: the window would then be a dependency of its own support code`,
      severity: 'error',
      from: { path: `^web/control/(${SUPPORT_DIRS.join('|')})/` },
      to: { path: `^web/control/(${WINDOWS.join('|')})/` },
    },
  ],
  options: { doNotFollow: { path: 'node_modules' }, moduleSystems: ['es6'] },
};
