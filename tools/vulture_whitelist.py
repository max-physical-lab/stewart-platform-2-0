# Vulture whitelist (tools/lint.sh step `vulture`; pyproject.toml [tool.vulture], min_confidence 80). An entry is a name
# vulture cannot see used, written as an attribute access so the scan counts it. Each entry carries its reason. None yet:
# the repo has no false positives at 80 %, and the tests' unused fakes were fixed rather than listed.
