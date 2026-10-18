"""The live session's wall-clock loop (host/live.py): each ~TICK of wall time
advances the simulated clock by that time × the timescale, at most
MAX_CHUNK at once and at most what advances in half a FRAME of wall (a
computer slower than the timescale still sends frames FRAME apart, not one
per 50 ms chunk: 5 Hz at rt 0.28); frames every FRAME; a failing step or
frame rebuilds the machine as it was, and failing again within RETRY s of
simulated time stops the session (fatal). It is Live's own thread, split out
for length: it uses Live's private state (_stop, _commands, _power, _frame,
_build, _set_mode, rt_*) on purpose, not through an interface."""

from __future__ import annotations

import time

from . import world

FRAME = 1 / 60  # s of wall time between frames
TICK = 0.004  # s of wall time per chunk
MAX_CHUNK = 0.05  # s of simulated time per chunk at most
COST_EMA = 0.2  # weight of the newest chunk in the wall-per-simulated-second estimate
RETRY = 1.0  # s of simulated time a restart must survive


def chunk(cost: float | None) -> float:
    """The most simulated time one chunk advances: MAX_CHUNK, or what advances in half a FRAME of
    wall at `cost` wall s per simulated s (None: not measured yet): a frame falls due within a
    chunk of its time, not up to a whole frame late (chunks of a whole FRAME sent 30 Hz, p90 33 ms)."""
    return MAX_CHUNK if not cost else min(MAX_CHUNK, FRAME / (2 * cost))


def ceiling(sim: float, adv: float, over: float, chunks: int, emit: float) -> float:
    """Simulated s per wall s of this loop flat out (no sleep, `chunk`-sized chunks), from what some
    chunks measured: `sim` s simulated in `adv` s of advancing, `over` s of the chunks' other
    work over `chunks` chunks, and `emit` s per frame (FRAME apart of wall time, so at most one a
    chunk). The chunks' own size (the timescale they ran at) only enters through the per-chunk
    overhead it spreads."""
    c = chunk(adv / sim)
    base = over / chunks + c * adv / sim  # one flat-out chunk's wall, frames aside
    if base + emit >= FRAME:  # a frame per chunk (frames are due FRAME apart, a frame's own time counted)
        return c / (base + emit)
    return max(0.0, 1 - emit / FRAME) * c / base  # frames FRAME apart take their share of the wall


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
        due = t0 + min(wall * live.k, chunk(live.cost))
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
            if live.plant.t > t0:
                c = (t_adv - now) / (live.plant.t - t0)
                live.cost = c if live.cost is None else live.cost + COST_EMA * (c - live.cost)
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
