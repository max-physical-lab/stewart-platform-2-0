"""The operator: a fresh `claude -p` with a shell, no settings and no memory, in an empty folder. What he ran and what it answered is read from his event stream."""

from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
import time
from collections.abc import Iterable
from typing import Any

from core.paths import ROOT

END_S = 900.0  # s an operator may take
REFUSED = re.compile(r'^\{"ok": false', re.M)  # the client's document says so (not a mode's `ok` inside `readiness`)
MAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")  # (a record made on a cloud machine lands on a public branch)

TOLD = """You operate a machine you have never seen: a plate on six motor-driven legs, with a camera over it and sometimes a ball on it. You have one command for it, and its hub is running:

    uv run python -m host.client --hub {url} <verb> ...

`... verbs` lists what it can do, `... <verb> --help` explains one. A pose is [x y z roll pitch yaw] in mm and degrees. {rule}
Use only that command (into head, tail, grep or jq if you like). Do not read the project's files, code or documents: if you cannot go on without them, stop and say so, that is worth knowing.

GOAL: {goal}

When it is done, or you are stuck, write a short account: what was wrong and what you did, then what stopped you or cost you time: which answer or help was missing, wrong or hard to read, by its verb. Say only what the machine told you."""
EMULATED = "It is an emulated machine: nothing can be damaged."
REAL = "Treat it as the real machine: do only what the goal needs, never get past a refusal or a guard, and if it faults or refuses, stop and say so."


def _text(content: Any) -> str:
    return content if isinstance(content, str) else "".join(b.get("text", "") for b in content or [])


def read(events: Iterable[str]) -> dict[str, Any]:
    """{account, steps: [[command, answer]], calls, failed, bytes (answered), tokens (written)} of an event stream."""
    asked: dict[str, str] = {}
    steps: list[list[str]] = []
    out: dict[str, Any] = {"account": "", "failed": 0, "tokens": 0}
    for line in events:
        try:
            event = json.loads(line)
        except ValueError:
            continue  # (cut off at the time limit)
        if event.get("type") == "result":
            out["account"] = event.get("result") or str(event.get("subtype"))
            out["tokens"] = (event.get("usage") or {}).get("output_tokens", 0)
        content = (event.get("message") or {}).get("content")
        for block in content if isinstance(content, list) else []:
            if block.get("type") == "tool_use":
                asked[block["id"]] = str(block["input"].get("command", ""))
            elif block.get("type") == "tool_result":
                answer = _text(block.get("content"))
                steps.append([asked.get(block["tool_use_id"], ""), answer])
                out["failed"] += bool(block.get("is_error") or REFUSED.search(answer))
    return {**out, "calls": len(steps), "bytes": sum(len(answer) for _, answer in steps), "steps": steps}


def work(url: str, goal: str, rule: str, model: str) -> dict[str, Any]:
    """One operator put on the hub at `url`: what `read` says of him, and the `secs` he took."""
    env = {k: v for k, v in os.environ.items() if k != "CLAUDECODE"}  # (set, claude refuses to start inside another)
    env |= {"PYTHONPATH": str(ROOT), "UV_PROJECT": str(ROOT)}  # the command works from any folder
    argv = f"claude -p --model {model} --tools Bash --allowedTools Bash --strict-mcp-config --verbose --output-format stream-json".split()
    began = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="sp2operator.") as empty:
        try:
            done = subprocess.run(
                [*argv, "--setting-sources", ""],
                input=TOLD.format(url=url, rule=rule, goal=goal),
                cwd=empty,
                env=env,
                capture_output=True,
                text=True,
                timeout=END_S,
            )
            said, trouble = done.stdout, done.stderr
        except subprocess.TimeoutExpired as e:
            said, trouble = (e.stdout or b"").decode(errors="replace"), f"no end within {END_S:g} s"
    out = read(MAIL.sub("<mail>", said).splitlines())
    if not out["calls"]:
        raise RuntimeError(f"the operator did not work: {(out['account'] or trouble)[-400:]}")
    return {**out, "account": out["account"] or trouble, "secs": round(time.monotonic() - began)}
