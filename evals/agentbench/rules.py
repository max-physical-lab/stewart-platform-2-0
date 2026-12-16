"""The brief's rules, read from the agent's shell commands (#1205): the CLI only, no source, no python of its own.

A shell command breaks the rules when it runs python other than the CLI (`python -m host.client`), runs a network, interpreter or version-control program (curl, wget, node, perl, ruby, git), or reads a file of the
repo with a file tool (cat, head, tail, sed, awk, grep, rg, find, ls, ...: a path in the repo's tree, a source or doc file, or the repo itself, `.`). A file tool on anything else is not a break: the agent's own
points file, or the output file of a command it ran in the background. Heredoc bodies are not commands (a heredoc may write the points file the CLI is given); quoted text is skipped."""

from __future__ import annotations

import re

PYTHON = re.compile(
    r"\bpython3?\b(?!\s+-m\s+host\.client\b)"
)  # (all python but the CLI, wherever it stands: a pipe stage, `sh -c`, `uv run python -c`)
OTHER = frozenset("curl wget node perl ruby git".split())
READERS = frozenset("cat head tail sed awk grep rg find ls wc less more tree bat nl od xxd file stat".split())
REPO = re.compile(
    r"(^|/)\.claude/worktrees/|^(\./)?(host|core|docs|tests|tools|evals|bench|control|firmware|design|deploy|cad|web|hwc)(/|$)|\.(py|md|toml)$|^\.\.?/?$"
)
HEREDOC = re.compile(r"<<-?\s*(['\"]?)(\w+)\1[^\n]*\n.*?\n\s*\2\b", re.S)
QUOTED = re.compile(r"'[^']*'|\"(?:[^\"\\]|\\.)*\"", re.S)
SPLIT = re.compile(r"\n|;|&&|\|\||(?<!>)&(?!>)|[({})`|]|\$\(")
ASSIGN = re.compile(r"^(?:\w+=\S*\s+)*")  # leading `VAR=value ` words


def runs_verb(command: str, verb: str) -> bool:
    """The command runs the CLI verb `verb` (a stage that has it as a word, not a `--help` look at it, a grep for it or a loop over verbs): `sp stop-script` yes, `sp stop-script --help` and `for v in stop-script wait` no."""
    for stage in SPLIT.split(QUOTED.sub("Q", HEREDOC.sub("H", command))):
        words = ASSIGN.sub("", stage.strip()).split()
        if (
            verb in words
            and words[0] not in {"grep", "echo", "printf", "for", "case"}
            and not {"--help", "-h"} & set(words)
        ):
            return True
    return False


def rule_breaks(command: str) -> list[str]:
    """What in `command` breaks the rules: "python", or the first word of each stage that runs a network/interpreter/vcs program or reads the repo (empty: the command keeps them)."""
    text = HEREDOC.sub("H", command)
    broke = ["python"] if PYTHON.search(text) else []
    for stage in SPLIT.split(QUOTED.sub("Q", text)):
        words = ASSIGN.sub("", stage.strip()).split()
        if words and (words[0] in OTHER or (words[0] in READERS and any(REPO.search(w) for w in words[1:]))):
            broke.append(words[0])
    return broke
