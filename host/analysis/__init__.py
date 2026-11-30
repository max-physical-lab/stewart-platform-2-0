"""The legs bench's offline analysis and identification tools (P1.14b: the retired legs package kept nothing the real backend calls; the control is
host.server's, the one verb table). Each module is a CLI over recorded runs (host/tapes/tape.py, host/tapes/tapestat.py) or a client of the served machine:

    uv run python -m host.analysis.gap RUN_A RUN_B ... one table of the runs' delay/error, each minus the first
    uv run python -m host.analysis.replay RUNFILE --hub dev   replay a recorded run's command on the served machine (host.client)
"""
