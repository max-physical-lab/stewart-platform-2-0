"""The JSON object of the operator's last REPORT line, read from the text or the `claude -p` JSON document at argv[1]; {} when there is none."""

import json
import sys

text = open(sys.argv[1]).read()
try:
    doc = json.loads(text)
    text = str((doc[-1] if isinstance(doc, list) else doc).get("result", text))
except (ValueError, AttributeError, IndexError):
    pass
at = text.rfind("REPORT:")
try:
    print(json.dumps(json.JSONDecoder().raw_decode(text[at + 7 :].strip().strip("`").strip())[0] if at >= 0 else {}))
except ValueError:
    print("{}")
