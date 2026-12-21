// The agent-page rule (.dependency-cruiser.cjs) for tools/lint.sh's depcruise-agent step, over exactly the config's `from`
// roots. Through the API, not the CLI: the CLI's config schema allows no `alias` in enhancedResolveOptions, and the alias is
// what resolves the bare `hwc/` imports the rule's threat model names (tests/web_reach.test.mjs cruises the same way).
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';
import { cruise } from 'dependency-cruiser';

const ROOT = fileURLToPath(new URL('..', import.meta.url));
const CFG = createRequire(import.meta.url)('../.dependency-cruiser.cjs'); // throws ".hwc-web missing" here when the link is absent
const { enhancedResolveOptions, doNotFollow, moduleSystems, preserveSymlinks } = CFG.options;
const { output, exitCode } = await cruise(
  ['web/main.js', 'web/shared', 'web/look'],
  { validate: true, baseDir: ROOT, ruleSet: { forbidden: CFG.forbidden }, doNotFollow, moduleSystems, preserveSymlinks, outputType: 'err' },
  enhancedResolveOptions,
);
if (exitCode) {
  console.error(output);
  process.exit(exitCode);
}
