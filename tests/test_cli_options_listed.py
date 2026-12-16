"""Every option of the generated CLI is in its row's usage line: what `verbs` prints and the verb table says is what the parser takes (#725).
Read from each command's own --help, so an option added to the parser by hand (not from the row's args or client_opts) is red until its row names it."""

import contextlib
import io
import re

import pytest

from host.client import cli

COMMANDS = cli.commands()


def help_options(words: list[str]) -> list[set[str]]:
    """One set of long option names per option the command's --help lists (`--dry, --no-dry` is one option), --help itself left out."""
    out = io.StringIO()
    with contextlib.redirect_stdout(out), pytest.raises(SystemExit):
        cli.parser().parse_args([*words, "--help"])
    found = []
    for line in out.getvalue().splitlines():
        head = re.match(r"^  (-\S.*?)(?:  |$)", line)
        if head:
            names = set(re.findall(r"--[\w-]+", head.group(1)))
            if names and names != {"--help"}:
                found.append(names)
    return found


@pytest.mark.parametrize("words, row", COMMANDS, ids=[" ".join(w) for w, _ in COMMANDS])
def test_every_option_is_in_the_rows_usage_line(words, row):
    usage = set(
        re.findall(r"--[\w-]+", row.cli)
    )  # (every name, an alternative after `|` too: `--on|--no-on` names both forms)
    missing = [sorted(n - usage) for n in help_options(words) if not n <= usage]
    assert not missing, (
        f"`{row.cli}` does not name {missing}: add it to the row's cli (host/contract/verbtable.py), with a ClientOpt when the client alone acts on it"
    )


def test_the_test_sees_the_two_it_was_written_for():
    mode = next(w for w, r in COMMANDS if w == ["mode"])
    assert {"--disturb"} in help_options(mode) and {"--steps"} in help_options(mode)
