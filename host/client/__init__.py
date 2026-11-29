"""host.client: a script's or an agent's end of the hub (api.py: the synchronous Client; cli.py: the command line, generated from
the verb and route tables). `uv run python -m host.client --help`."""

from .api import EXPECT, SETTLE, START, Client, Refused
from .cli import main

__all__ = ["EXPECT", "SETTLE", "START", "Client", "Refused", "main"]
