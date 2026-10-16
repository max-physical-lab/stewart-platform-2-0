"""保護機制實驗：PYTHONPATH=. uv run python -m bench.protection <port> <out_dir> [scenario ...]
共用執行器：bench/gaps.py 傳入自己的情境表。"""
from __future__ import annotations

import json
import sys
import time
import traceback
from pathlib import Path

from . import tests3 as P
from . import tests4 as Q
from . import tests5 as Q5
from .bridge import Bridge
from .campaign import restore, save
from .servo import Servo

TIGHT = (10, 30.0)    # 150 ms 視窗、30°
MANUAL = (20, 180.0)  # 手冊範例：300 ms、180°

SCENARIOS = [
    ("f6_unprotected", lambda s: P.runaway(s, "F6")),
    ("f6_9d_manual", lambda s: P.runaway(s, "F6", MANUAL)),
    ("f6_9d_tight", lambda s: P.runaway(s, "F6", TIGHT)),
    ("f5_unprotected", lambda s: P.runaway(s, "F5")),
    ("f5_9d_tight", lambda s: P.runaway(s, "F5", TIGHT)),
    ("false_trigger_tight", lambda s: P.false_trigger(s, TIGHT)),
    ("heartbeat_300ms", lambda s: P.heartbeat(s, 300)),
    ("criterion_stuck", Q.criterion),
    ("triggered_behavior", Q.triggered),
    ("lag_clear", Q.lag_clear),
    ("e_scan", lambda s: Q.criterion(s, [(60, 1, e) for e in (45, 90, 180, 360) for _ in range(2)])),
    ("w_scan", lambda s: Q.criterion(s, [(120, w, 10) for w in (10, 20, 40, 66) for _ in range(2)])),
    ("triggered_trace", Q5.triggered_trace),
    ("heartbeat2", Q5.heartbeat2),
    ("reenable_emi", Q5.reenable_emi),
    ("disabled_bus", Q5.disabled_bus),
    ("burst_hunt", Q5.burst_hunt),
    ("backlog", Q5.backlog),
    ("drain_check", Q5.drain_check),
    ("err39_decay", Q5.err39_decay),
]


def main(port: str, out: str, only: list[str], scenarios=None):
    scenarios = scenarios or SCENARIOS
    root = Path(out)
    (root / "raw").mkdir(parents=True, exist_ok=True)
    logf = open(root / "protection.log", "a")

    def log(msg):
        line = f"{time.strftime('%H:%M:%S')} {msg}"
        print(line, flush=True)
        logf.write(line + "\n"); logf.flush()

    br = Bridge(port)
    s = Servo(br, 3)
    if not (root / "config_original.json").exists():
        json.dump(s.snapshot(), open(root / "config_original.json", "w"), indent=1)
    try:
        for name, fn in scenarios:
            f = root / "raw" / f"{name}.json.gz"
            if (only and not any(o in name for o in only)) or f.exists():
                continue
            t0 = time.time()
            try:
                bus0 = br.status()
                cap, meta = fn(s)
                meta["bus"] = [bus0, br.status()]
                save(f, cap, meta, {"mode": 5, "ma": 3000}, t0)
                log(f"{name}: {time.time() - t0:.1f}s frames={len(cap.frames)} to={len(cap.timeouts)} "
                    f"err={len(cap.errors)} bus={meta['bus'][1]} rpm_now={s.rpm()} stall={s.stalled()}")
            except Exception:
                log(f"!! {name}\n{traceback.format_exc()}")
                s.safe_stop()
    finally:
        try:
            restore(s, log)
            json.dump(s.snapshot(), open(root / "config_final.json", "w"), indent=1)
        finally:
            br.close()


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2], sys.argv[3:])
