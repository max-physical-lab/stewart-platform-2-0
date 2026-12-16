"""The command line's `verbs` (host/client/help.py): the everyday commands in full, every other one named, short."""

import json
import re

from host.client.help import EVERYDAY, grouped_usage
from host.contract import verbs


def test_verbs_fit_one_screen_and_what_they_say_of_a_command_is_its_row():
    """agentbench 12-14: `verbs` was 3 KB of usage lines and said neither the state nor what a command takes, so `status` and `--help` followed it."""
    rows = {(v.type, v.action): v for v in verbs.on("real")}
    for key, said in EVERYDAY.items():
        if (row := rows.get(key)) is None:  # (the emulator's own: sim place)
            continue
        usage = said.split("  (")[0]
        assert usage.split()[0] == (row.cli or "").split()[0], (said, row.cli)
        assert set(re.findall(r"--[a-z-]+", usage)) <= set(re.findall(r"--[a-z-]+", row.cli or "")), (said, row.cli)
    hub = verbs.hello_verbs("real", verbs.PLATFORM)
    listing = json.dumps(grouped_usage(hub), indent=1)
    assert len(listing) < 1800, len(listing)
    for r in hub:  # (every command is named: in full, by its words, or its head's --help)
        if r.get("cli"):
            head = r["cli"].split()[0]
            assert head in listing, r["cli"]
            assert not r.get("stop") or " ".join(r["cli"].split()[1:2]).strip("[") in listing, r[
                "cli"
            ]  # (a stop by its full name)
