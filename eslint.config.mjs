// ESLint flat config: the web/ function-size gate (issue #163, CLAUDE.md rule 2 spirit for functions).
// Only two rules on purpose: cyclomatic complexity and function length. Everything else is out of scope
// here (tsc, knip and depcruise already cover types, unused exports and import cycles).
// Existing offenders are recorded in eslint-suppressions.json (ESLint >= 9.24 suppressions); the list may
// only shrink: `npx eslint --prune-suppressions` after a fix, and never `--suppress-all` to add entries.
export default [
  // build output and the vendored three library (tools/vendor-three.sh): not ours to lint
  { ignores: ["web/assets/**", "web/vendor/**"] },
  {
    files: ["web/**/*.js"],
    rules: {
      complexity: ["error", 15],
      "max-lines-per-function": ["error", { max: 50, skipBlankLines: true, skipComments: true }],
    },
  },
];
