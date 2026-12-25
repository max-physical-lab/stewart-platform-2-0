"""What became of the first command after a `LOG!` on the real link, read off the daemon's raw logs.

    uv run --frozen python -B h3r/rawword.py LINKS_DIR...

The word carries no closing zero, so the frame written next reaches the board's decoder as one with it. For each LOG! written: the next frame the host wrote (its
bytes split at the word), how much later, and whether an answer with its number came within 0.6 s; then the same for the frame after that."""

import gzip
import json
import os
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, os.getcwd())

from h3r import rawage  # noqa: E402
from host.link import wire  # noqa: E402

WORD = b"LOG!\n"
SILENT = (wire.Target,)  # (no answer is due)


def after(recs) -> list[dict]:
    down, up = b"", {}
    marks, sent = [], []  # (t of a word), (t, message, glued to a word)
    for t, d, b in recs:
        if d == 0:
            down += b
            while b"\0" in down or down == WORD:
                raw, _, down = down.partition(b"\0")
                if raw.startswith(WORD) or raw == WORD:
                    marks.append(t)
                    raw = raw[len(WORD) :]
                    if not raw:
                        down = b"" if not down else down
                        glued = True
                        continue
                    glued = True
                else:
                    glued = bool(marks) and not any(x[0] >= marks[-1] for x in sent)
                try:
                    sent.append((t, wire.decode(raw), glued))
                except wire.WireError:
                    pass
        else:
            up.setdefault("b", bytearray()).extend(b)
            if b"\0" in b:
                *whole, rest = bytes(up["b"]).split(b"\0")
                up["b"] = bytearray(rest)
                for raw in whole:
                    try:
                        m = wire.decode(raw)
                    except wire.WireError:
                        continue
                    if hasattr(m, "seq") and not isinstance(m, wire.StatusMsg):
                        up.setdefault("ans", []).append((t, m.seq, type(m).__name__))
    out = []
    for t0 in marks:
        nxt = [x for x in sent if x[0] >= t0][:3]
        out.append({"word": t0, "next": [{"after_s": round(t - t0, 3), "what": type(m).__name__, "action": getattr(m, "action", None), "glued": g, "answered": any(s == getattr(m, "seq", None) and 0 <= ta - t < 0.6 for ta, s, _ in up.get("ans", []))} for t, m, g in nxt]})
    return out


def main() -> None:
    segs = sorted({p.name: p for x in sys.argv[1:] for p in Path(x).glob("link-202612[12]*.jsonl.raw.*") if p.name.split(".raw.")[1].split(".")[0].isdigit()}.items())
    n, rows = 0, []
    for name, p in segs:
        if name[5:20] < "20261219-232500":
            continue
        n += 1
        try:
            data = gzip.open(p).read() if p.suffix == ".gz" else p.read_bytes()
        except (OSError, EOFError):
            continue
        if WORD not in data:
            continue
        for r in after(rawage.records(p)):
            rows.append(r)
            print(json.dumps({"seg": name[5:20] + name.split(".raw.")[1], **r}), flush=True)
    first = [r["next"][0] for r in rows if r["next"]]
    print(f"# {n} raw segments since 12-19 23:25, LOG! written {len(rows)} times; the next frame: {dict(Counter((x['what'], str(x['action']), 'answered' if x['answered'] else 'NOT answered') for x in first))}")


if __name__ == "__main__":
    main()
