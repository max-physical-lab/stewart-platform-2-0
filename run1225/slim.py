"""The operator's transcript (argv[1]) without what the harness put into it: the assistant's turns and the tools' answers, their times and token counts. The branch that carries it is public."""

import json
import re
import sys

MAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")
out = []
for line in open(sys.argv[1]):
    try:
        d = json.loads(line)
    except ValueError:
        continue
    m = d.get("message") or {}
    blocks = m.get("content")
    if d.get("type") not in ("assistant", "user") or not isinstance(blocks, list):
        continue
    kept = [b for b in blocks if isinstance(b, dict) and b.get("type") in ("tool_use", "tool_result") or b.get("type") == "text" and d["type"] == "assistant"]
    if d["type"] == "assistant" or kept:
        msg = {k: m[k] for k in ("id", "role", "model", "usage") if k in m} | {"content": kept}
        out.append(MAIL.sub("<mail>", json.dumps({"type": d["type"], "timestamp": d.get("timestamp"), "message": msg})))
open(sys.argv[1], "w").write("\n".join(out) + "\n")
