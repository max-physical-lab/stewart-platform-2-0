"""The host's device clocks by name ("g474", "esp", "camd"): one ClockModel each, made on first use (a device not heard from has none),
all with the same `rise` and `rebase` (the G474's firmware numbers: host/link/fwcfg.py RISE, PLAY_REBASE; the owner passes them)."""

from __future__ import annotations

from .model import ClockModel


class Clocks:
    def __init__(self, rise: float, rebase: float):
        self.rise, self.rebase = rise, rebase
        self._by: dict[str, ClockModel] = {}

    def __getitem__(self, name: str) -> ClockModel:
        m = self._by.get(name)
        if m is None:
            m = self._by[name] = ClockModel(self.rise, self.rebase)
        return m

    def __contains__(self, name: str) -> bool:
        return name in self._by

    def items(self) -> list[tuple[str, ClockModel]]:
        return list(self._by.items())
