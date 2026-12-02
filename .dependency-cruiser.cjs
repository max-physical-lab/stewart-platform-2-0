// The agent page's reach rule (CLAUDE.md rule 6). Read-only: web/index.html's module entry (web/main.js) and every module under
// web/shared and web/look must not reach hwc's ui kit (hwc/web/ui/) nor web/control/ui.js (which re-exports it).
//
// Threat model: a developer's ACCIDENTAL import, static or literal dynamic, written directly, through a relative path, through a link
// (.hwc-web or any other: dependency-cruiser resolves symlinks to real paths) or through the bare `hwc/` prefix (aliased to the kit's
// directory, or HWC_WEB when tools/node-test.sh sets it). Not an adversarial loader emulation: tests/web_reach.test.mjs also scans each
// reached module's AST (computed import(), Worker, SharedWorker, serviceWorker) and pins the HTML loading surface.
// node_modules is never followed: the importmap's three and three/addons/ come from the CDN, checked there as bare names.
// Out of scope: a type-only `@typedef {import(...)}` in a comment (no runtime load); .css (no JS).
const { existsSync, realpathSync } = require('node:fs');
const { join, relative } = require('node:path');

/** The kit's real directory. A missing link fails with the one fix (npm run lint creates the link). */
function kitDir(path) {
  if (!existsSync(path)) throw new Error('.hwc-web missing: run npm run lint');
  return realpathSync(path);
}
const ROOT = realpathSync(__dirname);
const HWC_WEB = kitDir(process.env.HWC_WEB ?? join(ROOT, '.hwc-web'));
// dependency-cruiser names a module relative to the cruise's baseDir, so the kit's real path is matched from the repo, escaped.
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
// not enumerable: the depcruise CLI validates and clones the config (structuredClone; a function or an extra key is refused); tests read them by name
Object.defineProperties(module.exports, { HWC_WEB: { value: HWC_WEB }, kitDir: { value: kitDir } });
