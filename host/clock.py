"""The live session's wall-clock loop (host/live.py): each ~TICK of wall time
advances the simulated clock by that time × the timescale, at most
MAX_CHUNK at once; frames every FRAME; a failing step or frame rebuilds the
machine as it was, and failing again within RETRY s of simulated time stops
the session (fatal). It is Live's own thread, split out for length: it uses
Live's private state (_stop, _commands, _power, _frame, _build, _set_mode,
rt_*) on purpose, not through an interface."""

from __future__ import annotations

import time

from . import world

FRAME = 1 / 60  # s of wall time between frames
TICK = 0.004  # s of wall time per chunk
MAX_CHUNK = 0.05  # s of simulated time per chunk at most
RETRY = 1.0  # s of simulated time a restart must survive


def ceiling(sim: float, adv: float, over: float, chunks: int, emit: float) -> float:
    """Simulated s per wall s of this loop flat out (no sleep, MAX_CHUNK chunks), from what some
    chunks measured: `sim` s simulated in `adv` s of advancing, `over` s of the chunks' other
    work over `chunks` chunks, and `emit` s per frame (FRAME apart of wall time, so at most one a
    chunk). The chunks' own size (the timescale they ran at) only enters through the per-chunk
    overhead it spreads."""
    base = over / chunks + MAX_CHUNK * adv / sim  # one flat-out chunk's wall, frames aside
    if base + emit >= FRAME:  # a frame per chunk (frames are due FRAME apart, a frame's own time counted)
        return MAX_CHUNK / (base + emit)
    return max(0.0, 1 - emit / FRAME) * MAX_CHUNK / base  # frames FRAME apart take their share of the wall


def run(live) -> None:
    """The session thread (host/live.py Live): commands, then a chunk of simulated
    time, then maybe a frame, until stopped."""
    wall_last = last_frame = time.perf_counter()
    restarted = False
    while not live._stop.is_set():
        t_cmd = time.perf_counter()
        live._commands()
        wall_last += time.perf_counter() - t_cmd  # a rebuild's second is not simulated
        now = time.perf_counter()
        wall, wall_last = now - wall_last, now
        t0 = live.plant.t
        due = min(t0 + wall * live.k, t0 + MAX_CHUNK)
        try:
            if world.fell(live.plant):
                live.emit({"type": "error", "message": "the ball fell off the plate"})
            live.runner.advance(due)
            t_adv = time.perf_counter()
            live._power()
            live.rt_sim += live.plant.t - t0
            live.rt_wall += wall
            # the ceiling's parts (live._frame): advancing, per chunk, per frame
            live.rt_adv += t_adv - now
            live.rt_over += time.perf_counter() - t_adv
            live.rt_chunks += 1
            if now - last_frame >= FRAME:
                last_frame = now
                t_f = time.perf_counter()
                live.emit(live._frame())
                live.rt_emit = time.perf_counter() - t_f
        except Exception as e:  # noqa: BLE001 — any failure of the simulation or its report
            if restarted and live.plant.t < RETRY:
                live.emit({"type": "error", "message": f"simulation stopped (failed twice): {e}",
                           "fatal": True})
                return
            mode, on = live.mode, live.host.power == "on"
            try:
                live._build(live.ball, on)
                live._set_mode(mode if on else "idle")
            except Exception as e2:  # noqa: BLE001 — cannot even start again
                live.emit({"type": "error", "message": f"simulation stopped (restart failed): {e2}", "fatal": True})
                return
            live.emit({"type": "error", "message": f"simulation failed, restarted: {e}", "restarted": True})
            wall_last = time.perf_counter()  # the rebuild's own time is not simulated
            restarted = True
            continue
        restarted = restarted and live.plant.t < RETRY
        time.sleep(max(0.0, TICK - (time.perf_counter() - now)))
