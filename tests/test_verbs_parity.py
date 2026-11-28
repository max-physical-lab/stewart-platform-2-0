"""The two interfaces of one verb table (12-verb-catalog.md §6): every row is reachable from the CLI or says why not."""

from host import verbs


def test_cli_none_has_reason():
    for v in verbs.rows():
        assert (v.cli is None) == bool(v.cli_why), f"{v.name}: a CLI usage or a reason it has none (cli_why), not both"
