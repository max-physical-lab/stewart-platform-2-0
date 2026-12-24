"""#997: a script that reads `host.client`'s output asks for `--full`. The reply without it is the short form (host/client/brief.py), free to change:
a script matching its text breaks silently (#996: a flash polled 40 times for two fields the short form leaves out)."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SELECTED_BY = ("tools/*.sh", "tools/*.py", "deploy/*.sh", "deploy/*.py")
INVOKES = re.compile(
    r"""-m["',\s]+host\.client(?![.\w])"""
)  # the command line itself (not `host.client.keeper`, not an import)


def unstructured(text: str) -> list[str]:
    """The lines that run the client and read its output without `--full` (`>/dev/null`: only the exit code is read)."""
    lines = re.sub(r"\\\n\s*", " ", text).splitlines()
    ran = [ln.strip() for ln in lines if INVOKES.search(ln) and not ln.lstrip().startswith("#")]
    return [ln for ln in ran if "--full" not in ln and ">/dev/null" not in ln]


def scripts() -> list[Path]:
    return sorted(p for d in ("tools", "deploy") for p in (ROOT / d).rglob("*") if p.suffix in (".sh", ".py"))


def test_no_script_reads_the_short_reply():
    bad = {str(p.relative_to(ROOT)): found for p in scripts() if (found := unstructured(p.read_text()))}
    assert not bad, f"pass --full (the stable, whole document) or discard stdout: {bad}"


def test_the_guard_sees_an_unflagged_read():
    assert unstructured('C() { uv run python -m host.client --hub "$hub" "$@" 2>&1 | tail -1; }')
    assert unstructured("s=$(uv run python -m host.client \\\n    status)") and unstructured(
        'run([py, "-m", "host.client", "status"])'
    )
    assert not unstructured('uv run python -m host.client --hub x "$@" --full | tail -1')
    assert not unstructured("uv run python -m host.client power enable >/dev/null || exit 2")
    assert not unstructured("# uv run python -m host.client status\nuv run python -m host.client.keeper")
    assert any(INVOKES.search(p.read_text()) for p in scripts())  # (it is looking where the callers are)
