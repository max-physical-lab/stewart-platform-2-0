"""The two interfaces of one verb table: every row is reachable from the CLI or says why not."""

import base64
from pathlib import Path

import pytest

from host.contract import verbs

SELECTED_BY = (
    "*.py",
    "tests/fixtures/verbs.json",
)  # the parser's rows and the fixture derive from the verb table; the subcommand scan reads host/


def test_cli_none_has_reason():
    for v in verbs.rows():
        assert (v.cli is None) == bool(v.cli_why), f"{v.name}: a CLI usage or a reason it has none (cli_why), not both"


_BLOB = Path(__file__).parent / "fixtures" / "crank_traj_sample.json"  # (any file: a blob is its bytes)
SAMPLE = {
    "num": ("2.5", 2.5),
    "int": ("3", 3),
    "leg": ("1", 1),
    "str": ("abc", "abc"),
    "slug": ("ab-1", "ab-1"),
    "pose": ("1,2,3,4,5,6", [1.0, 2.0, 3.0, 4.0, 5.0, 6.0]),
    "deg6": ("1,2,3,4,5,6", [1.0, 2.0, 3.0, 4.0, 5.0, 6.0]),
    "ma6": ("300", [300] * 6),
    "xy": ("20,-10", [20.0, -10.0]),
    "legs": ("0,4", [0, 4]),
    "json": (str(Path(__file__).parent / "fixtures" / "routine_params_sample.json"), {"secs": 6.0}),
    "blob": (str(_BLOB), base64.b64encode(_BLOB.read_bytes()).decode()),
}


def example(row) -> tuple[list[str], dict]:
    """A row's `cli` string read as a usage line, every placeholder given a sample of its argument's type: (argv, the arguments)."""
    from host.client import cli

    toks = [t.strip("[]") for t in row.cli.split() if t.strip("[]") not in ("…", "")]
    by, pos = {a.name: a for a in row.args}, [a for a in row.args if a.pos]
    own = {o.name.replace("-", "_"): o.kind for o in getattr(row, "client_opts", ())}
    argv, want, i = list(cli.command_words(row.cli)), {}, len(cli.command_words(row.cli))

    def sample(a):
        if a.type == "enum":
            return a.choices()[0], a.choices()[0]
        if (
            a.lo is not None
        ):  # a bounded argument (verbs.Arg): a sample inside its bounds (the CLI refuses the rest, as the host does)
            mid = round((a.lo + a.hi) / 2, 3) if a.type == "num" else int(a.lo)
            return str(mid), mid if a.type != "ma6" else [mid] * 6
        return SAMPLE[a.type]

    while i < len(toks):
        t = toks[i]
        if t.startswith("--"):
            name = t.split("|")[0][2:].replace("-", "_")
            a = by.get(name)
            if a is None:  # the client's own option (verbs.ClientOpt): on the command line, not in the message
                argv += [t] if own[name] == "flag" else [t, "2.5"]
                i += own[name] != "flag"  # (its value placeholder)
            elif a.type == "bool":
                argv.append(t.split("|")[0])
                want[name] = True
            else:
                text, want[name] = sample(a)
                argv += [t, text]
                i += 1
        elif t == "k=v":
            argv.append("a=1")
            want["a"] = 1.0
        else:  # a placeholder: the next positional argument
            a = pos.pop(0)
            text, want[a.name] = sample(a)
            argv.append(text)
        i += 1
    return argv, want


def test_every_cli_round_trips():
    """Each row's usage line, parsed by the generated CLI, is that row's message (and every argument it names is the row's)."""
    from host.client import cli

    ap = cli.parser()
    for v in verbs.rows():
        if not v.cli or "*" in v.gui_only:
            continue
        argv, want = example(v)
        ns = ap.parse_args(argv)
        assert ns.row is v, (v.name, argv)
        assert cli.message(ns) == {"type": v.type, **({"action": v.action} if v.action else {}), **want}, (v.name, argv)
    from host.tools.routetable import ROUTES

    for r in ROUTES:
        if r.cli is None:  # a route with no CLI usage says why (cli_why): nothing to round-trip
            continue
        argv, want = example(r)
        ns = ap.parse_args(argv)
        assert ns.row is r and {k: getattr(ns, k) for k in want} == want, (r.path, argv)


def test_no_handwritten_subcommands():
    """host/client/cli.py is the only module of the host that builds subcommands of the hub (rl/'s research CLIs are not the
    host's). host/tools/calcli.py, host/calrun/skipwatch.py, host/analysis/currentsweep.py, host/analysis/followfault.py and
    host/analysis/gyroresidual.py are the others: offline tools, never hub verbs."""
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    out = sorted(str(f.relative_to(root)) for f in (root / "host").rglob("*.py") if "add_parser(" in f.read_text())
    want = sorted(
        [
            "host/tools/calcli.py",
            "host/calrun/skipwatch.py",
            "host/analysis/currentsweep.py",
            "host/analysis/followfault.py",
            "host/analysis/gyroresidual.py",
            "host/client/cli.py",
        ]
    )
    assert out == want, (
        f"add_parser modules not listed here: {sorted(set(out) - set(want))}; "
        f"listed but gone: {sorted(set(want) - set(out))} (an offline tool joins the list above with its reason)"
    )


def test_gui_only_has_no_flag():
    from host.client import cli

    ap = cli.parser()
    for ws, row in cli.commands():
        for name in getattr(row, "gui_only", ()):
            with pytest.raises(SystemExit):
                ap.parse_args([*ws, f"--{name.replace('_', '-')}"])


def test_every_route_is_listed():
    """Every non-static route of the emulator's and the real machine's server is a row of ROUTES on that kind, and no other."""
    from host.session import machsel
    from host.tools.routetable import ROUTES
    from host.server import make_app

    static = ("/", "/ws", "/assets/{name}", "/runs", "/hwc")
    for kind, app in (("emu", make_app()), ("real", make_app(machine=machsel.parse("real:/dev/null")))):
        paths = {r.resource.canonical for r in app.router.routes() if r.resource is not None}
        api = {p for p in paths if p.startswith("/api/")}
        listed = {r.path for r in ROUTES if kind in r.kinds and r.path.startswith("/api/")}
        assert api == listed, (kind, api ^ listed)
        assert not [p for p in paths if p and p not in api and not p.startswith(static)], (
            kind,
            paths - api,
        )  # ("": the web/ catch-all)


def test_every_camd_post_route_is_a_verb_row():
    """camd's POST routes (camd_http.POST_PATHS) and the camd rows of the verb table name the same actions."""
    from vision import camd_http

    rows = {v.action for v in verbs.rows() if v.type == "camd"}
    routes = {p.removeprefix("/") for p in camd_http.POST_PATHS}
    assert rows == routes, rows ^ routes


FIXTURE = "tests/fixtures/verbs.json"  # the table, for tests/control_verbs.test.mjs (node reads no Python)


def _arg(a) -> dict:
    """An argument as the page reads it: its type, its enum's values (the table's own list) or its integer bounds."""
    out = {"type": a.type}
    if a.source is not None:
        out["choices"] = list(a.choices())
    if a.lo is not None:
        out["lo"], out["hi"] = a.lo, a.hi
    return out


def fixture() -> list[dict]:
    """Every row of the table: its widget (null: none), and its arguments, which the page's widget placeholders read."""
    from host.contract import verbs

    return [{"verb": v.name, "widget": v.widget, "args": {a.name: _arg(a) for a in v.args}} for v in verbs.rows()]


def generated() -> dict[str, str]:
    """The page's copy of the verb table: every row of it (tools/regen.py writes it and judges it stale)."""
    import json

    return {FIXTURE: json.dumps(fixture(), indent=1) + "\n"}
