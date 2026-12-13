"""host/client/asks.py ask(): an answered verb's wait and the answer an agent is shown (not the page's copy of it)."""

from types import SimpleNamespace
from typing import Any, cast

from host.client import asks
from host.client.api import Client


def _ask(msg: dict, answer: object) -> object:
    c: Any = SimpleNamespace(ask=lambda m, wait: answer)
    return asks.ask(cast(Client, c), msg, 1.0)


def test_a_compiled_routines_plot_data_is_said_as_its_size_not_sent_to_an_agent():
    plot = {"t": [0.0, 0.1, 0.2], "y": [1, 2, 3]}
    got = _ask({"type": "routines", "action": "compile"}, {"id": "c1", "plot": plot})
    assert got == {"id": "c1", "plot": {"omitted": "the control page's plot data", "samples": 3}}
    other = _ask({"type": "routines", "action": "list"}, {"routines": [{"name": "a", "preview": [1]}], "plot": plot})
    assert isinstance(other, dict) and other["plot"] == plot  # (only a compile's plot is the page's)
    assert other["routines"] == [{"name": "a"}]  # (a row's preview is the pages' drawing: `routines get NAME` keeps it, #792)
