// The control page's module graph, checked by `npm run lint` (tools/lint.sh): no import cycle under web/control, and
// no window folder importing a sibling window folder. A plain config for the depcruise CLI (the CLI validates its
// schema and clones the config, so the agent-page rule in .dependency-cruiser.cjs, which takes the kit alias, is
// checked by tests/web_reach.test.mjs instead).
// A window's shared code lives in a support folder (notice/, gate/, proto/, chart/, window/); two windows sharing
// code through each other would make one window's build depend on another's. The window folders are listed once here.
const WINDOWS = ['win', 'disturb', 'catch', 'calibrate', 'compare'];
const SUPPORT = ['notice', 'gate', 'proto', 'chart', 'window'];
const windowRules = WINDOWS.map((w) => ({
  name: `no-cross-window-${w}`,
  comment: `window folder ${w}/ must not import another window folder: move shared code to a support folder (notice/, gate/, proto/, chart/, window/)`,
  severity: 'error',
  from: { path: `^web/control/${w}/` },
  to: { path: `^web/control/(?!${w}/)(${WINDOWS.join('|')})/` },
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
    {
      name: 'no-support-imports-window',
      comment: 'a support folder (notice/, gate/, proto/, chart/, window/) is shared by the windows, so it must not import a window folder: the window would then be a dependency of its own support code',
      severity: 'error',
      from: { path: `^web/control/(${SUPPORT.join("|")})/` },
      to: { path: `^web/control/(${WINDOWS.join("|")})/` },
    },
  ],
  options: { doNotFollow: { path: 'node_modules' }, moduleSystems: ['es6'] },
};
