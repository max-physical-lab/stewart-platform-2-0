"""匯流排/同步實驗解碼：板上時戳，延遲、回覆計數、告警歸屬。"""
from __future__ import annotations

import gzip
import json
from collections import defaultdict
from typing import TypedDict

import numpy as np


class Svc(TypedDict):
    lat_ms: list[float]
    replies30: list[int]


def raw(path):
    with gzip.open(path, "rt") as f:
        return json.load(f)


def service_table(d):
    """{(kind, k): dict(lat_ms=[...], replies30=[...])}：查詢 0x32 的延遲、該次試驗收到幾個 0x30 回覆。"""
    fr = sorted(d["frames"])
    t32 = np.array([t for t, c, h in fr if h.upper().startswith("32")])
    t30 = np.array([t for t, c, h in fr if h.upper().startswith("30")])
    sends = sorted(d["sends"])
    out: defaultdict[tuple[str, int], Svc] = defaultdict(lambda: Svc(lat_ms=[], replies30=[]))
    q = [(t, lbl) for t, h, lbl in sends if lbl.startswith("sv:") and lbl.count(":") == 2]
    for i, (t, lbl) in enumerate(q):
        _, kind, k = lbl.split(":")
        t_next = q[i + 1][0] if i + 1 < len(q) else t + 30000
        t_first = next((x for x, h, l2 in sends if l2 == f"sv:{kind}:{k}:x" and t - 3000 < x <= t), t)
        row = out[(kind, int(k))]
        j = np.searchsorted(t32, t, side="right")
        if j < len(t32) and t32[j] < t_next:
            row["lat_ms"].append((t32[j] - t) / 1e3)
        row["replies30"].append(int(((t30 > t_first) & (t30 < t_next)).sum()))
    return dict(out)
