"""The legs bench console: a research tool for sim-vs-real experiments on the legs-apart bench (no platform on the cranks).

    uv run python -m host.legs.daemon --machine emu|real:<dev>   one process owns the G474 (or the emulator): HTTP page + API, run records
    uv run python -m host.legs.replay RUNFILE --port N            replay a recorded run's command on a daemon
    uv run python -m host.legs.gap RUN_A RUN_B ... [--ledger F]   one table of the runs' delay/error, each minus the first
    uv run python -m host.legs.protocol OUTDIR                    the identification trajectories (chirps, steps) as {name, dt, traj} json
    uv run python -m host.legs.frf RUN ...                        coherence-gated command -> read frequency response of a run

The one seam is `host.machsel` (a machine spec: real:<dev> | emu); everything above it is the same code on either machine.
Modules: runstat (pure delay/error algorithm), frf + protocol (the response and what excites it), record (run-file format), safety (limits and start validation, pure), run (one run's
progress), engine (the control loop's state machine over a Session), ops (operator verbs), page + daemon (HTTP and ctl-file seam).
"""
