// The control page's module graph, checked by `npm run lint` (tools/lint.sh): no import cycle under web/control. A plain
// config for the depcruise CLI (the CLI validates its schema and clones the config, so the agent-page rule in
// .dependency-cruiser.cjs, which takes the kit alias, is checked by tests/web_reach.test.mjs instead).
module.exports = {
  forbidden: [
    {
      name: 'no-cycles-in-control',
      comment: 'a cycle makes two modules load each other: one of them takes the value from the other module that it needs (status <-> power was one)',
      severity: 'error',
      from: { path: '^web/control/' },
      to: { circular: true },
    },
  ],
  options: { doNotFollow: { path: 'node_modules' }, moduleSystems: ['es6'] },
};
