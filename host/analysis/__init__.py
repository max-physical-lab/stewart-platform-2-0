"""The legs bench's offline analysis and identification tools (P1.14b: host/legs keeps nothing the real backend calls; the control is
host.server's, the one verb table). Each module is a CLI over recorded runs (host/tape.py, host/tapestat.py) or a client of the served machine:

    uv run python -m host.analysis.protocol OUTDIR     the identification trajectories (chirps, steps) as {name, dt, traj} json
    uv run python -m host.analysis.frf RUN ...         coherence-gated command -> read frequency response of a run
    uv run python -m host.analysis.gap RUN_A RUN_B ... one table of the runs' delay/error, each minus the first
    uv run python -m host.analysis.replay RUNFILE --hub dev   replay a recorded run's command on the served machine (host.client)
"""
