"""The level step of a recalibration (host/served/recalibrate.py), the Stewart's: the prepare motion at home, the base's level and the six legs
fitted from its IMU samples (host/cal/prepfit.py) and stored through `calrun.adopt`."""

from __future__ import annotations

from typing import Any

import numpy as np
from hwc.serve.control import lease as leases

from host.base.refused import PASSING as PASSING_CODES
from host.served.recalwait import PASSING_S, End, Wait

LEVEL_S = 90.0  # s for the level step: its certification walk, the 16 s motion and the recording's hand-over


class Level:
    """One level step. `page`: the page that asked the job, `issuer`: its (who, client). After `run`, `tail` is the job result's word on it."""

    def __init__(self, live: Any, session: Any, page: Any, issuer: tuple, wait: Wait):
        self.live, self._session, self._page, self._issuer, self._wait = live, session, page, issuer, wait
        self._level_note = ""  # why the level step measured nothing (empty: it stored, or has not run)
        self._level_deg: list[float] | None = None  # the stored level (deg), for the done result's why

    def run(self) -> None:
        """The prepare motion at home: play it recorded under this job's Work, fit the level and the legs (host/cal/prepfit.py),
        store through `calrun.adopt`. No IMU section in the store (or no gyro gains in it), ranges never heard, or a silent IMU:
        not measured (`_level_note`), done as before, unless the stored level is stale (`_level_unmeasured`). A slipped leg or
        a fit past the bars ends the job, storing nothing, as does a motion that did not run its own length to `done`. The
        motion's recording is the tape every routine run keeps; the ESP's stream is the daemon's, tapped by that recording."""
        from host.cal import imucal
        from host.calrun import calreads
        from host.served import realscripts
        from host.session.scriptrun import ScriptRun
        from kin.crank import CrankIK

        live, s = self.live, self._session
        store = calreads.store(s)
        doc = store.read()
        if not isinstance(doc.get(imucal.KEY), dict):
            self._level_note = "the store has no IMU section"
            self._level_unmeasured(store, doc)
            return
        cal = imucal.of(doc)
        if cal.kg is None:
            self._level_note = "the stored IMU section has no gyro gains"
            self._level_unmeasured(store, doc)
            return
        p = s.ready()[0]
        ik = CrankIK(p.rig)
        page = self._page if live.lease is not None and live.lease.holder == self._page else None
        loaded, rec, srec = self._level_setup(page)

        self._wait.again(lambda: realscripts.start(live, page, loaded, rec), PASSING_CODES, PASSING_S)
        mode = s.host.mode
        assert isinstance(mode, ScriptRun)
        self._wait.until(
            lambda: not isinstance(s.host.mode, ScriptRun), LEVEL_S, "failed", "the level motion did not end"
        )
        if rec is None and live.recs.session_rec is not srec:
            raise End("failed", "the level motion: its session recording ended under it")
        if not mode.over(s.host.t):
            raise End("failed", f"the level motion was held before its end ({mode.outcome()})")
        if (outcome := mode.outcome()) != "done":
            raise End("failed", f"the level motion ended {outcome}")
        st = s.machine.status()
        if st.state != "on":
            raise End("failed", f"the level motion: the machine is {st.state}" + (f": {st.fault}" if st.fault else ""))
        run, events, trim, meta, simulated = self._level_take(mode, rec, srec)
        if (out := self._level_measure(cal, ik, p.home, run, events, trim, meta, simulated)) is None:
            self._level_unmeasured(store, doc)
            return
        from host.served import routinerun

        name = rec.name if rec is not None else routinerun.run_name(loaded.name, taken=live.recs.names())
        self._level_store(store, doc, name, out)

    def _level_unmeasured(self, store, doc) -> None:
        """A step that measured nothing ends `level` when the stored level is stale (Balance stays refused for it, and
        doing the step again changes nothing); no stored level, or one that still stands: done as before."""
        from host.cal import imucal

        if stale := imucal.trim_why(doc, store.history()):
            raise End("level", f"level not measured: {self._level_note}; {stale}")

    def _level_rows(self, events, meta, simulated):
        """The taken run's IMU samples (stamp, arrive, force, rate), or None (its why in `_level_note`): ranges unheard."""
        from host.sense import imumount as IM
        from host.tapes import imutape

        cfg = IM.parse_cfg(str(meta.get("imu_cfg") or ""))
        if cfg is None and not simulated:
            self._level_note = "the IMU ranges were never heard"
            return None
        rows = imutape.samples([(e["t"], e["seq"], e["text"]) for e in events if e["kind"] == "aux"], cfg or IM.RESET)
        return (
            np.array([r[5] for r in rows], float),
            np.array([r[0] for r in rows], float),
            np.array([r[2] for r in rows], float).reshape(-1, 3),
            np.array([r[3] for r in rows], float).reshape(-1, 3),
        )

    def _level_measure(self, cal, ik, home, run, events, trim, meta, simulated) -> dict | None:
        """The fit from the taken run, or None (its why in `_level_note`): a silent IMU measures nothing;
        a slipped leg or a fit past the bars ends the job storing nothing."""
        from host.cal import prepfit

        if (got_rows := self._level_rows(events, meta, simulated)) is None:
            return None
        got = prepfit.stills(run, *got_rows, ik, trim)
        if got["why"]:
            self._level_note = "; ".join(got["why"])
            return None
        out = prepfit.fit(got, cal.A, cal.ka, cal.kg, ik, home)
        if out.get("slipped"):
            raise End("slipped", next(w for w in out["why"] if "slipped" in w))
        if out["why"]:
            raise End("level", "; ".join(out["why"]))
        return out

    def _level_setup(self, page):
        """The motion as a routine to play (its table sampled here, judged at its start like any routine) and its
        recording: its own, unless a session recording that does not give way already taps the run."""
        import numpy as np
        from hwc.serve.routines.model import from_offsets
        from hwc.serve.routines.script import offsets as script_offsets
        from hwc.serve.routines.shape import waypoints

        from host.cal import prepfit
        from host.calrun import calroutine
        from host.served import realmodes, realrecord, realscripts, realsessionrec, routinerun

        live = self.live
        script = waypoints(prepfit.POSES, [prepfit.MOVE_S] * len(prepfit.POSES), [prepfit.DWELL_S] * len(prepfit.POSES))
        ts = np.arange(0.0, script.duration + 1e-9, 0.01)
        routine = from_offsets(script_offsets(script, ts), 10_000)
        loaded = routinerun.Loaded(
            "prep-level",
            routine.id,
            routine,
            None,
            {"generator": "waypoints", "params": calroutine.holds(prepfit.POSES, prepfit.DWELL_S, prepfit.MOVE_S)},
        )
        _, spec = live.snapshot()
        srec = live.recs.session_rec
        rec = None
        if srec is None or realsessionrec.auto(srec):
            taken = live.recs.names()
            meta = {
                "script": realscripts.ROUTINE,
                "params": loaded.params,
                **loaded.meta,
                "machine": str(spec),
                **leases.owner_meta(live, page),
            }
            rec = realrecord.ServedRecording(
                routinerun.run_name(loaded.name, taken=taken),
                f"{spec} machine: {loaded.script().label}",
                meta,
                taken=taken,
            )
            realmodes.refuse_second_tap(live, rec)
        return loaded, rec, srec

    def _level_take(self, mode, rec, srec):
        """The motion's run and its aux events: the run's own recording once its tap is handed over, else the session
        recording cut to the motion's span."""
        s = self._session
        if rec is not None:
            self._wait.until(
                lambda: rec._heard is None and rec.ticks() > 0,
                LEVEL_S,
                "failed",
                "the level recording's hand-over did not happen",
            )
            run, _sent, events = rec.kept()
            return run, events, rec.trim, rec.meta, rec.simulated()
        run, _sent, events = srec.snapshot()
        begin, end = mode.t0 + mode.home.T, mode.progress.last or mode.t0 + mode.progress.duration
        return (
            run.between(begin, end),
            [e for e in events if begin <= e["t"] <= end],
            s.host.trim,
            srec.meta,
            srec.simulated(),
        )

    def _level_store(self, store, doc, name: str, out: dict) -> None:
        """The fit's record beside its header (what it was fitted through), adopted by the one writer."""
        self._wait.check()
        import json

        from core import paths
        from host.calrun import caladopt

        d = paths.imu_dir(name)
        d.mkdir(parents=True, exist_ok=True)
        (d / "header.json").write_text(json.dumps({"store": doc}))
        (d / "level.json").write_text(
            json.dumps({k: out[k] for k in ("level_deg", "level_sd_deg", "k", "bias_g", "why")})
        )
        caladopt.adopt(store, "level", name, self._issuer[0], self._issuer[1])
        self._level_deg = [float(x) for x in out["level_deg"]]

    def tail(self) -> str:
        """The done result's word on the level step: stored (its degrees), or not measured (its why)."""
        if self._level_deg is not None:
            x, y = self._level_deg
            return f", level {x:+.2f}° {y:+.2f}°"
        return f", level not measured: {self._level_note}" if self._level_note else ""
