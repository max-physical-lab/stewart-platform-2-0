from __future__ import annotations

from pathlib import Path

from . import plots2
from .plots import f_overshoot, f_step_sizes, f_steps, f_track


def render_all(summary, docs, out: Path):
    for old in out.glob("*.png"):
        old.unlink()
    jobs = [lambda: f_step_sizes(docs, out), lambda: f_steps(docs, out), lambda: f_overshoot(summary, out),
            lambda: f_track(summary, out)] + plots2.jobs(summary, docs, out)
    for fn in jobs:
        try:
            fn()
        except Exception as e:  # 單張失敗不影響其他
            print("plot failed:", repr(e))
