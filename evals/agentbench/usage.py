"""What a cold agent spent, read from its transcript (a subagent's JSONL): steps taken, steps that failed, bytes the tool answered with.

One step is one tool call; a failed step is one whose answer carries `"ok": false` (the CLI's own verdict), `command not found`, a traceback or the harness's error flag. A call to any tool but the shell is counted
as a rule break (the brief allows the CLI only) and reported, not scored."""

from __future__ import annotations

import json
from pathlib import Path

HANDBACK = "SubagentHandback"  # (the agent's closing report: not a step)
FAILED_MARKS = ('"ok": false', "command not found", "Traceback (most recent call last)")


def _text(content: object) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(str(b.get("text", "")) for b in content if isinstance(b, dict))
    return ""


def _count(b: dict, names: dict[str, str], out: dict) -> None:
    """One content block of the transcript, counted into `out`."""
    if b.get("type") == "tool_use" and b.get("name") != HANDBACK:
        names[b["id"]] = b["name"]
        out["calls"] += 1
        out["violations"] += 0 if b["name"] == "Bash" else 1
        out["commands"].append(str((b.get("input") or {}).get("command", "")))
    elif b.get("type") == "tool_result" and b.get("tool_use_id") in names:
        text = _text(b.get("content"))
        out["bytes"] += len(text)
        out["failed"] += 1 if b.get("is_error") or any(m in text for m in FAILED_MARKS) else 0


def measure(path: str | Path) -> dict:
    """{calls, failed, bytes, violations, commands} of one transcript (commands: the shell command of every step, in order)."""
    names: dict[str, str] = {}  # tool_use id -> tool name
    out: dict = {"calls": 0, "failed": 0, "bytes": 0, "violations": 0, "commands": []}
    for line in Path(path).read_text().splitlines():
        try:
            blocks = (json.loads(line).get("message") or {}).get("content")
        except ValueError:
            continue
        for b in blocks if isinstance(blocks, list) else []:
            if isinstance(b, dict):
                _count(b, names, out)
    return out
