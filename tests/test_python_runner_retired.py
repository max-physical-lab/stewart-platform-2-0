"""#1303: the Python real-time runner is retired and the rtcore daemon is the only runner. Reintroducing its switch (SP2_RTCORE),
one of its deleted files, or an import of a deleted module fails here, in lint, with no trailer to excuse it. The retired paths are
the finished migration's old_paths, named here so the guard outlives the migration file."""

import ast
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SELECTED_BY = ("*.py", "*.sh", "*.toml", "*.json", "*.ts", "*.mjs", "*.js", "*.yml", "*.yaml")

RETIRED_MODULES = frozenset(
    {
        "host.link.ask",
        "host.link.lagwatch",
        "host.link.linkcore",
        "host.link.linkio",
        "host.link.linklog",
        "host.link.linkrx",
        "host.link.linksup",
        "host.link.rtt",
        "host.link.slowwrite",
        "host.link.targetgap",
        "host.link.turnjump",
        "host.machine.mpwr",
        "host.machine.realmachine",
        "host.served.realrun",
        "tests.pymachinestub",
        "tests.linkkit",
    }
)
SWITCH = re.compile(r"\bSP2_RTCORE\b")

# every old_path of the finished rtcore migration, plus the deleted linkkit test helper, whose module the import check
# below has always named
RETIRED_PATHS = frozenset(
    {
        "host/link/ask.py",
        "host/link/lagwatch.py",
        "host/link/linkcore.py",
        "host/link/linkio.py",
        "host/link/linklog.py",
        "host/link/linkrx.py",
        "host/link/linksup.py",
        "host/link/rtt.py",
        "host/link/slowwrite.py",
        "host/link/targetgap.py",
        "host/link/turnjump.py",
        "host/machine/mpwr.py",
        "host/machine/realmachine.py",
        "host/served/realrun.py",
        "tests/pymachinestub.py",
        "tests/linkkit.py",
    }
)


def _tracked(suffixes: tuple[str, ...]) -> list[Path]:
    out = subprocess.run(
        ["git", "-C", str(ROOT), "ls-files"], capture_output=True, text=True, check=True
    ).stdout.split()
    return [
        ROOT / p
        for p in out
        if p.endswith(suffixes)
        and not p.startswith(("docs/", "rtcore/"))
        and p != "tests/test_python_runner_retired.py"
    ]


def test_the_switch_is_not_reintroduced() -> None:
    hits = [
        str(p.relative_to(ROOT))
        for p in _tracked((".py", ".sh", ".toml", ".json", ".ts", ".mjs", ".js", ".yml", ".yaml"))
        if SWITCH.search(p.read_text(errors="replace"))
    ]
    assert not hits, f"SP2_RTCORE is retired (#1303; the daemon is the only runner): {hits}"


def test_no_retired_path_comes_back() -> None:
    back = sorted(p for p in RETIRED_PATHS if (ROOT / p).exists())
    assert not back, f"retired (#1303) paths must stay deleted; the daemon is the only runner: {back}"


def test_no_module_imports_a_retired_module() -> None:
    bad: list[str] = []
    for path in _tracked((".py",)):
        tree = ast.parse(path.read_text(errors="replace"), filename=str(path))
        for node in ast.walk(tree):
            names: list[str] = []
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module] + [f"{node.module}.{a.name}" for a in node.names]
            if not isinstance(node, ast.stmt):
                continue  # (ast.walk yields expressions too; only statements carry a line number here)
            for name in names:
                if name in RETIRED_MODULES:
                    bad.append(f"{path.relative_to(ROOT)}:{node.lineno} imports {name}")
    assert not bad, "retired (#1303) modules must not be imported:\n" + "\n".join(bad)
