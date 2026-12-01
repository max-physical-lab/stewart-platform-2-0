// The agent page's reach rule (CLAUDE.md rule 6). Read-only: web/index.html's module entry (web/main.js) and every module under
// web/shared and web/look must not reach hwc's ui kit (hwc/web/ui/, served at /hwc/ui/) nor web/control/ui.js (which re-exports it).
//
// Threat model: a developer's accidental import, static or literal dynamic, written directly, through a relative path, through a
// symlink (.hwc-web, or any other link: dependency-cruiser resolves symlinks to real paths, preserveSymlinks stays off) or through the
// bare `hwc/` prefix (aliased to the .hwc-web directory, or HWC_WEB when node-test.sh sets it). Not an adversarial emulation of the
// browser loader: computed import() specifiers and the page's HTML loading surface are not followed here; tests/web_reach.test.mjs
// pins the HTML surface as a snapshot and scans the reached modules for computed imports, Worker and serviceWorker, and loadSimplifier calls.
//
// `three` and `three/addons/` come from the importmap's CDN, so they are not walked: node_modules is never followed.
// Out of scope: a type-only `@typedef {import(...)}` in a comment (no runtime load); .css is not walked (hwc/ui has no CSS, and CSS runs no JS).
// Used by tests/web_reach.test.mjs (the rule, against the real repo and against temporary trees that break it).
const { existsSync, realpathSync } = require('node:fs');
const { join, relative } = require('node:path');

const ROOT = realpathSync(__dirname);
const HWC_PATH = process.env.HWC_WEB ?? join(ROOT, '.hwc-web');
if (!existsSync(HWC_PATH)) throw new Error('.hwc-web missing: run npm run lint');
const HWC_WEB = realpathSync(HWC_PATH);
// dependency-cruiser names a module relative to the cruise's baseDir and follows links to the real path, so the kit's real directory
// (wherever the .hwc-web link or the alias points) is matched by its path from the repo, escaped; a leading (^|/) takes any relative prefix.
const esc = (s) => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
const KIT_UI = `(^|/)${esc(relative(ROOT, HWC_WEB))}/ui/`;

module.exports = {
  forbidden: [
    {
      name: 'agent-page-stays-off-the-ui-kit',
      comment: 'Rule 6: the read-only agent page and the shared modules it loads take no UI kit, directly or transitively.',
      severity: 'error',
      from: { path: ['^web/main\\.js$', '^web/(shared|look)/'] },
      to: { reachable: true, path: [KIT_UI, '^web/control/ui\\.js$'] },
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
