"""Where a cold agent's cost went: its transcript read as bytes per verb, retries, failed calls and `--help` reads (so a fix can name "this output cost 8 KB and 2 retries", not a score).

`uv run python -m evals.agentbench.breakdown TRANSCRIPT.jsonl`

A step's verb is read from its shell command (the words after `--hub X`, or after the agent's own shell function): a heuristic, shown as a table sorted by the bytes the tool answered with. A command run again unchanged is a retry."""

from __future__ import annotations

import argparse
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

from .usage import FAILED_MARKS, HANDBACK, _text

VERB = re.compile(
    r"(?:--hub\s+\S+|\b[a-z]{1,4}\b(?=\s+(?:routines|cal|sim|mode|power|move|run|runs|status|sense|readiness|verbs|hello|ladder|script|stop|wait|park|rec|light|fan|esp|stream|target|claim)\b))\s+([a-z][\w.-]*(?:\s+[a-z][\w.-]*)?)"
)
DEFINITION = re.compile(
    r"\b\w+\(\)\s*\{[^}]*\}\s*;?"
)  # (the agent's shell function: its body names the hub, not a verb)


FAMILIES = {"routines", "cal", "power", "sim", "runs", "calrun", "rec"}  # (verbs whose second word names the action)


def verbs_of(command: str) -> list[str]:
    """The verbs a shell command runs, in order (a second word counts only for a verb family: `routines compile`, `cal history`)."""
    out = []
    for m in VERB.finditer(DEFINITION.sub("", command)):
        words = m.group(1).split()
        out.append(
            " ".join(words[:2])
            if words[0] in FAMILIES and len(words) > 1 and not words[1].startswith("-")
            else words[0]
        )
    return out or ["(shell)"]


def steps(path: str | Path) -> list[dict]:
    """[{command, verbs, bytes, failed, help}] one per tool call, in order."""
    pending: dict[str, dict] = {}
    out: list[dict] = []
    for line in Path(path).read_text().splitlines():
        try:
            blocks = (json.loads(line).get("message") or {}).get("content")
        except ValueError:
            continue
        for b in blocks if isinstance(blocks, list) else []:
            if not isinstance(b, dict):
                continue
            if b.get("type") == "tool_use" and b.get("name") != HANDBACK:
                cmd = str((b.get("input") or {}).get("command", ""))
                pending[b["id"]] = {
                    "command": cmd,
                    "verbs": verbs_of(cmd),
                    "bytes": 0,
                    "failed": False,
                    "help": "--help" in cmd,
                }
                out.append(pending[b["id"]])
            elif b.get("type") == "tool_result" and b.get("tool_use_id") in pending:
                text = _text(b.get("content"))
                pending[b["tool_use_id"]]["bytes"] = len(text)
                pending[b["tool_use_id"]]["failed"] = bool(b.get("is_error") or any(m in text for m in FAILED_MARKS))
    return out


def breakdown(path: str | Path) -> dict:
    """{by_verb: {verb: {calls, bytes, failed}}, retries, helps, help_bytes, total_bytes}."""
    st = steps(path)
    by: dict[str, dict] = defaultdict(lambda: {"calls": 0, "bytes": 0, "failed": 0})
    for s in st:
        v = by["+".join(s["verbs"])]
        v["calls"], v["bytes"], v["failed"] = v["calls"] + 1, v["bytes"] + s["bytes"], v["failed"] + s["failed"]
    seen = Counter(s["command"] for s in st)
    return {
        "by_verb": dict(sorted(by.items(), key=lambda kv: -kv[1]["bytes"])),
        "retries": sum(n - 1 for n in seen.values()),
        "helps": sum(s["help"] for s in st),
        "help_bytes": sum(s["bytes"] for s in st if s["help"]),
        "total_bytes": sum(s["bytes"] for s in st),
    }


def main() -> None:
    ap = argparse.ArgumentParser(prog="evals.agentbench.breakdown")
    ap.add_argument("transcript")
    got = breakdown(ap.parse_args().transcript)
    print(
        f"{got['total_bytes']} B in all; {got['helps']} --help reads ({got['help_bytes']} B); {got['retries']} repeated commands"
    )
    for verb, v in got["by_verb"].items():
        print(f"  {verb:34s} {v['calls']:3d} calls {v['bytes']:7d} B {v['failed']:2d} failed")


if __name__ == "__main__":
    main()
