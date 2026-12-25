"""The verb rows the control page gets in hello, as JSON on stdout: tools/node-test.sh writes them to tests/verb_rows.json (not in git) before it
runs the page tests."""

import json

from host.contract import verbs


def page_rows() -> dict:
    """Hello rows merged by key for a page that can connect to real or emu."""
    out: dict = {}
    for kind in ("real", "emu"):
        for row in verbs.hello_verbs(kind):
            out.setdefault((row["type"], row["action"]), row)
    return out


if __name__ == "__main__":
    print(json.dumps(list(page_rows().values()), indent=2))
