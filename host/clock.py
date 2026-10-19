"""The live session's wall-clock loop (host/live.py): each ~TICK of wall time
advances the simulated clock by that time × the timescale, at most
MAX_CHUNK at once and at most what advances in half a FRAME of wall (a
computer slower than the timescale still sends frames FRAME apart, not one
per 50 ms chunk: 5 Hz at rt 0.28); frames every FRAME; a failing step or
frame (or the commands' pass) rebuilds the machine as it was, and failing
again within RETRY s of simulated time after that restart stops the session
(fatal). It is Live's own thread, split out
for length: it uses Live's private state (_stop, _commands, _power, _frame,
_build, _set_mode, rt_*, cost, gate, still) on purpose, not through an interface;
while its gate is shut (no page: host/server.py; the user's Pause: host/gate.py)
it parks: no simulated time, no frames, no wake-ups (~0 CPU). Paused, it first
applies the commands sent before the Pause and sends one frame that says so
(kept as `still`: a page joining while paused is shown it); parked, it is
written to disk if the server keeps it (live.keep: host/snapshot.py)."""

from __future__ import annotations

import threading
import time
import weakref

from . import qos, snapshot, world

FRAME = 1 / 60  # s of wall time between frames
TICK = 0.004  # s of wall time per chunk
MAX_CHUNK = 0.05  # s of simulated time per chunk at most
COST_EMA = 0.2  # weight of the newest chunk in the wall-per-simulated-second estimate
RT_EMA = 0.1  # weight of the newest frame interval in the reported rt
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


def rates(live) -> None:
    """At a frame: live.rt averaged over the frames since the last, and live.rt_max, the fastest
    this computer runs (ceiling), from the chunks since the last frame; their counts restart.
    Only a flat-out window (it ran under the timescale) can lower rt_max: one that kept up only
    raises it. Kept up at a low timescale, the thread mostly sleeps and macOS runs it on the
    efficiency cores, so its chunks cost up to 2× what flat out does (rt_max 0.11 at 1/16× where
    flat out ran 0.34–0.59); extrapolated as if flat out, that held the page's SIM slider down."""
    if live.rt_wall > 0:
        live.rt += RT_EMA * (live.rt_sim / live.rt_wall - live.rt)
    if live.rt_sim > 0 and live.rt_chunks:
        x = ceiling(live.rt_sim, live.rt_adv, live.rt_over, live.rt_chunks, live.rt_emit)
        ran = live.rt_sim / live.rt_wall if live.rt_wall > 0 else 0.0
        x = max(x, ran)  # what it ran is a floor
        flat = live.rt_wall > 0 and ran < 0.95 * live.k  # a timescale change restarts the window (live._sim)
        if live.rt_max is None:  # the first window after a build, flat out or not: a low guess rises later
            live.rt_max = x
        elif flat or x > live.rt_max:  # flat out, or kept up and shows it runs faster
            live.rt_max += RT_EMA * (x - live.rt_max)
    live.rt_sim = live.rt_wall = live.rt_adv = live.rt_over = 0.0
    live.rt_chunks = 0


def thread(live) -> threading.Thread:
    """The session's thread (not started). It holds `live` by weakref until it runs: a Thread's
    args are a strong reference, a Live <-> Thread cycle only gc breaks, so a Live never started or
    stopped would keep its plant (and a wall child process) until a collection."""
    ref = weakref.ref(live)

    def main() -> None:
        if (it := ref()) is not None:
            run(it)
    return threading.Thread(target=main, name="live", daemon=True)


def run(live) -> None:
    """The session thread (host/live.py Live): commands, then a chunk of simulated
    time, then maybe a frame, until stopped. Ahead of batch work (host/qos.py)."""
    qos.interactive()
    wall_last = last_frame = time.perf_counter()
    restarted = None  # the simulated time the last restart began at, until it has survived RETRY s
    while not live._stop.is_set():
        if not live.gate.open:
            try:
                park(live)
            except Exception as e:  # noqa: BLE001 — its frame or a command failed while parked: start anew
                fatal(live, f"simulation stopped (while parked): {e}")
                return
            wall_last = last_frame = time.perf_counter()  # the wall it was parked is not simulated
            continue
        try:
            t_cmd = time.perf_counter()
            live._commands()  # each command's failure is its page's; one of the pass itself is the session's
            wall_last += time.perf_counter() - t_cmd  # a rebuild's second is not simulated
            now = time.perf_counter()
            wall, wall_last = now - wall_last, now
            t0 = live.plant.t
            due = t0 + min(wall * live.k, chunk(live.cost))
            if world.fell(live.plant) and live.mode == "balance":  # a throw that misses is the world's own
                live.emit({"type": "error", "message": "the ball fell off the machine"})
            live.runner.advance(due)
            t_adv = time.perf_counter()
            live._power()
            live.rt_sim += live.plant.t - t0
            live.rt_wall += wall
            # the ceiling's parts (rates): advancing, per chunk, per frame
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
        except Exception as e:  # noqa: BLE001 — any failure of the simulation, its report or the commands' pass
            if restarted is not None and live.plant.t - restarted < RETRY:  # since the restart, not since t 0:
                fatal(live, f"simulation stopped (failed twice): {e}")  # a cold machine starts at t ≥ LANDING
                return
            mode, on = live.mode, live.host.power == "on"
            try:
                live._build(live.ball, on)
            except Exception as e2:  # noqa: BLE001 — cannot even start again
                fatal(live, f"simulation stopped (restart failed): {e2}")
                return
            said = f"simulation failed, restarted: {e}"
            try:
                live._set_mode(mode if on else "idle")
            except Exception as e2:  # noqa: BLE001 — all or nothing: the machine is whole, idle; the mode is the operator's to ask again
                said += f" ({mode} not resumed: {e2})"
            live.emit({"type": "error", "message": said, "restarted": True})
            wall_last = time.perf_counter()  # the rebuild's own time is not simulated
            restarted = live.plant.t
            continue
        if restarted is not None and live.plant.t - restarted >= RETRY:
            restarted = None
        time.sleep(max(0.0, TICK - (time.perf_counter() - now)))


def fatal(live, message: str) -> None:
    """The session dies (its thread returns after this): nothing of it is kept (host/snapshot.py)."""
    live.fatal = True
    if live.keep is not None:
        snapshot.discard(live.keep)
    live.emit({"type": "error", "message": message, "fatal": True})


def park(live) -> None:
    """The gate shut: paused, the commands sent before the Pause (or taken during it) are applied
    and a frame says it is paused (`still`); the session is written to disk if the server keeps it
    (only when it changed); then the thread waits without waking, until the gate opens or changes
    (a Resume and a Pause again while it worked: it looks again, and says so again). Opened, the
    file goes: it is what the session was while parked, and it runs on from there."""
    gate = live.gate
    while not gate.open and not live._stop.is_set():
        v = gate.version
        if gate.paused:
            live._commands()
            live.still = live._frame()
            live.emit(live.still)
        if live.keep is not None:  # kept as it stands: a server restart from here boots nothing (host/snapshot.py)
            try:
                snapshot.keep(live, live.keep)
            except Exception as e:  # noqa: BLE001 — not kept; the session goes on
                print(f"live snapshot not written: {type(e).__name__}: {e}", flush=True)
        gate.wait(v)
    live.still = None
    if live.keep is not None and not live._stop.is_set():  # running again: a restart must not go back to it
        snapshot.discard(live.keep, live)
