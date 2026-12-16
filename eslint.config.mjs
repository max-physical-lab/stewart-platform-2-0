// ESLint flat config: the web/ function-size gate (issue #163, CLAUDE.md rule 2 spirit for functions).
// Only three rules on purpose: cyclomatic complexity, advisory function length, and one statement per line.
// Everything else is out of scope here (tsc, knip and depcruise already cover types, unused exports and import cycles).
// max-lines-per-function is a non-blocking warning at 80 (ADR-0017) while complexity <= 15 and
// max-statements-per-line <= 1 prevent horizontal packing.
export default [
  // build output and the vendored three library (tools/vendor-three.sh): not ours to lint
  { ignores: ["web/assets/**", "web/vendor/**"] },
  {
    files: ["web/**/*.js"],
    rules: {
      complexity: ["error", 15],
      "max-lines-per-function": ["warn", { max: 80, skipBlankLines: true, skipComments: true }],
      "max-statements-per-line": ["error", { max: 1 }],
    },
  },
];
