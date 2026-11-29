"""The legs bench's record and analysis (no control here: the crank-level rig is host/crankrig/, served by host.server; docs/unify-plan/04 P1.7).

    uv run python -m host.legs.replay RUNFILE --hub dev       replay a recorded run's command on the served machine (host.client)
    uv run python -m host.legs.gap RUN_A RUN_B ... [--ledger F]   one table of the runs' delay/error, each minus the first
    uv run python -m host.legs.protocol OUTDIR                    the identification trajectories (chirps, steps) as {name, dt, traj} json
    uv run python -m host.legs.frf RUN ...                        coherence-gated command -> read frequency response of a run

Modules: runstat (pure delay/error algorithm), frf + protocol (the response and what excites it), record (run-file format), gap (the table),
replay (the hub's legs.start with a run's command).
"""
