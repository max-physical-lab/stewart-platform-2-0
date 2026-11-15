"""The lab's multi-drive experiment: one reference on several drives at once (bench/group_run.py), recorded to design/out/lab-group/."""
from __future__ import annotations

import json
import math
import threading
import time
from pathlib import Path

import numpy as np

from . import group_run

OUT = Path(__file__).resolve().parent.parent / "design" / "out" / "lab-group"
LIMITS = {"hz": (100, 1000), "div": (1, 4), "lead": (0, 10), "stagger": (0, 1), "ma": (100, 3000), "amplitude": (0.01, 720)}


class GroupRun:
    def __init__(self, rig):
        self.rig = rig
        self.guard = threading.Lock()
        self.cancel = threading.Event()
        self.active = False
        self.status = "idle"
        self.progress: dict = {}
        self.result: dict | None = None
        self.config: dict = {}

    def start(self, ids, req: dict) -> str:
        rig = self.rig
        try:
            ids = [int(i) for i in ids]
            cfg = {"profile": req.get("profile", "sine"), **{k: float(req[k]) for k in ("amplitude", "omega", "duration", "rise", "fall")}}
            cfg["omega_end"] = float(req.get("omega_end") or cfg["omega"])
            hz, div, lead, stagger, ma = (float(req[k]) for k in ("hz", "div", "lead", "stagger", "ma"))
        except (KeyError, TypeError, ValueError):
            return "invalid group parameters"
        vals = {"hz": hz, "div": div, "lead": lead, "stagger": stagger, "ma": ma, "amplitude": cfg["amplitude"]}
        bad = [k for k, (lo, hi) in LIMITS.items() if not math.isfinite(vals[k]) or not lo <= vals[k] <= hi]
        if (cfg["profile"] not in ("sine", "step", "sweep") or not ids or len(set(ids)) != len(ids) or len(ids) > 6 or bad
                or not all(math.isfinite(cfg[k]) for k in ("omega", "omega_end", "duration", "rise", "fall"))
                or not (cfg["omega"] > 0 and cfg["omega_end"] > 0 and cfg["duration"] > 0 and cfg["rise"] >= 0 and cfg["fall"] >= 0 and cfg["rise"] + cfg["fall"] <= cfg["duration"])):
            return "invalid parameters" + (f" ({', '.join(bad)} out of range: " + ", ".join(f"{k} {LIMITS[k][0]}–{LIMITS[k][1]}" for k in bad) + ")" if bad else ": check drives, omega, duration, rise + fall <= duration")
        if cfg["duration"] > 60:
            return "invalid parameters: duration is capped at 60 s"
        missing = [i for i in ids if i not in rig.servos]
        if missing:
            return f"drives not found: {missing}"
        with self.guard:
            if self.active or rig.osc.active:
                return "an experiment is already running"
            ticket = rig.lab.begin("experiment")
            if ticket is None:
                return "device busy: stop or wait before starting"
            self.cancel = ticket.cancelled
            self.config = {"ids": ids, **cfg, "hz": hz, "div": int(div), "lead": lead, "stagger": stagger, "ma": int(ma)}
            self.active, self.status, self.progress, self.result = True, "preparing", {}, None
        threading.Thread(target=self._run, args=(ids, cfg, hz, int(div), lead, stagger, int(ma), ticket), daemon=True).start()
        return f"group experiment started on {ids}"

    def stop(self):
        self.cancel.set()

    def snapshot(self) -> dict:
        with self.guard:
            return {"active": self.active, "status": self.status, "progress": dict(self.progress), "config": dict(self.config), "result": self.result}

    def _run(self, ids, cfg, hz, div, lead, stagger, ma, ticket):
        rig, reason, result = self.rig, "completed", None
        try:
            group_run.prepare(rig, ids, ma, ticket, lambda m: self._set(status=m))
            self._set(status="running")
            res = group_run.play(rig, ids, cfg, hz, div, lead, stagger, self.cancel, lambda p: self._set(progress=p))
            reason = res["reason"]
            row, save = group_run.summarize(rig, ids, res, cfg, hz, div, lead)
            run_id = time.strftime("%Y%m%d-%H%M%S")
            OUT.mkdir(parents=True, exist_ok=True)
            np.savez_compressed(OUT / f"{run_id}.npz", **save)
            row.update({"run_id": run_id, "config": self.config, "load_balanced": round(group_run.bus_load((len(ids) + 1) // 2, hz, div), 3),
                        "load_one_bus": round(group_run.bus_load(len(ids), hz, div), 3)})
            (OUT / f"{run_id}.json").write_text(json.dumps(row, indent=1))
            result = row
        except InterruptedError:
            reason = "stopped"
        except Exception as exc:
            reason = f"error: {exc}"
            try:
                rig.stop_all()
            except Exception:
                pass
        finally:
            with self.guard:
                self.active, self.status, self.result = False, reason, result
            rig.lab.finish(ticket, "" if reason in ("stopped", "completed") else reason)

    def _set(self, **kw):
        with self.guard:
            for k, v in kw.items():
                setattr(self, k, v)
