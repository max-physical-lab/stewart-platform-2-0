"""What a cold agent spent, read from its transcript (a subagent's JSONL): steps taken, steps that failed, bytes the tool answered with.

One step is one tool call; a failed step is one whose answer carries `"ok": false` (the CLI's own verdict), `command not found`, a traceback or the harness's error flag. A call to any tool but the shell (and the plumbing of waiting for one's own
background command) is counted as a rule break (the brief allows the CLI only), and so is a shell command that breaks the brief (rules.py); the count is reported, and a trial that has one does not pass (report.py)."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from .rules import rule_breaks

HANDBACK = "SubagentHandback"  # (the agent's closing report: not a step)
PLUMBING = frozenset(
    {"Monitor", "ToolSearch", "mcp__ccd_session__read_app_message"}
)  # (not the machine, not the source: how an agent waits for its own background command and reads the harness's message notice; not a rule break)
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
        command = str((b.get("input") or {}).get("command", ""))
        out["violations"] += int(b["name"] not in PLUMBING | {"Bash"} or bool(rule_breaks(command)))
        out["commands"].append(command)
    elif b.get("type") == "tool_result" and b.get("tool_use_id") in names:
        text = _text(b.get("content"))
        out["bytes"] += len(text)
        out["failed"] += 1 if b.get("is_error") or any(m in text for m in FAILED_MARKS) else 0


def _seconds(stamps: list[str]) -> float | None:
    """First to last timestamp of the transcript, s (the agent's wall time, thinking included)."""
    try:
        t = [datetime.fromisoformat(s.replace("Z", "+00:00")) for s in stamps]
    except ValueError:
        return None
    return round((max(t) - min(t)).total_seconds(), 1) if len(t) > 1 else None


def _first(stamps: list[str]) -> float | None:
    """The transcript's first timestamp as epoch s (when the agent started)."""
    try:
        return min(datetime.fromisoformat(s.replace("Z", "+00:00")) for s in stamps).timestamp() if stamps else None
    except ValueError:
        return None


def measure(path: str | Path) -> dict:
    """{calls, failed, bytes, violations, secs, began, out_tokens, commands} of one transcript (commands: the shell command of every step, in order; secs: its wall time)."""
    names: dict[str, str] = {}  # tool_use id -> tool name
    out: dict = {"calls": 0, "failed": 0, "bytes": 0, "violations": 0, "commands": []}
    stamps: list[str] = []
    tokens: dict[
        str, int
    ] = {}  # message id -> its output tokens (a message streamed in several lines repeats its id: the largest count is its total)
    for line in Path(path).read_text().splitlines():
        try:
            doc = json.loads(line)
        except ValueError:
            continue
        stamps += [doc["timestamp"]] if isinstance(doc.get("timestamp"), str) else []
        msg = doc.get("message") or {}
        n = (msg.get("usage") or {}).get("output_tokens")
        if isinstance(n, int) and msg.get("id"):
            tokens[msg["id"]] = max(tokens.get(msg["id"], 0), n)
        blocks = msg.get("content")
        for b in blocks if isinstance(blocks, list) else []:
            if isinstance(b, dict):
                _count(b, names, out)
    out["secs"] = _seconds(stamps)
    out["began"] = _first(stamps)
    out["out_tokens"] = (
        sum(tokens.values()) or None
    )  # (what the agent wrote: its reasoning and commands; None when the transcript carries no usage)
    return out
