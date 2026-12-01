// The agent page's reach rule (CLAUDE.md rule 6). Read-only: web/index.html's module entry (web/main.js) and every module under
// web/shared and web/look must not reach hwc's ui kit (hwc/web/ui/, served at /hwc/ui/) nor web/control/ui.js (which re-exports it).
//
// Threat model: a developer's accidental import, static or literal dynamic, written directly, through a relative path, through a
// symlink (.hwc-web, or any other link: dependency-cruiser resolves symlinks to real paths, preserveSymlinks stays off) or through the
// bare `hwc/` prefix (aliased to the .hwc-web directory, or HWC_WEB when node-test.sh sets it). Not an adversarial emulation of the
// browser loader: computed import() specifiers and the page's HTML loading surface are not followed here; tests/web_reach.test.mjs
// pins the HTML surface as a snapshot and scans the reached modules for computed imports and workers.
//
// `three` and `three/addons/` come from the importmap's CDN, so they are not walked: node_modules is never followed.
// Used by tests/web_reach.test.mjs (the rule, against the real repo and against temporary trees that break it).
const { join } = require('node:path');

const HWC_WEB = process.env.HWC_WEB ?? join(__dirname, '.hwc-web');

module.exports = {
  forbidden: [
    {
      name: 'agent-page-stays-off-the-ui-kit',
      comment: 'Rule 6: the read-only agent page and the shared modules it loads take no UI kit, directly or transitively.',
      severity: 'error',
      from: { path: ['^web/main\\.js$', '^web/(shared|look)/'] },
      to: { reachable: true, path: ['(^|/)hwc/web/ui/', '^web/control/ui\\.js$'] },
    },
  ],
  options: {
    // Dynamic imports count: `import('x')` is a dependency like any other (the default dependency types include it).
    doNotFollow: { path: 'node_modules' },
    moduleSystems: ['es6'],
    preserveSymlinks: false,
    enhancedResolveOptions: {
      alias: { hwc: HWC_WEB },
      extensions: ['.js', '.mjs', '.json'],
      conditionNames: ['import', 'default'],
      mainFields: ['module', 'main'],
    },
  },
};
