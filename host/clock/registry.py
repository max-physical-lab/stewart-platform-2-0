"""The host's device clocks by name ("g474", "esp", "camd"): one ClockModel each, made on first use (a device not heard from has none),
all with the same `rise` and `rebase` (the G474's firmware numbers: host/link/fwcfg.py RISE, PLAY_REBASE; the owner passes them)."""

from __future__ import annotations

from .model import ClockModel


class Clocks:
    def __init__(self, rise: float, rebase: float):
        self.rise, self.rebase = rise, rebase
        self._by: dict[str, ClockModel] = {}
        self._rebase: dict[str, float] = {}  # a device's own rebase (`reset`)

    def __getitem__(self, name: str) -> ClockModel:
        m = self._by.get(name)
        if m is None:
            m = self._by[name] = ClockModel(self.rise, self._rebase.get(name, self.rebase))
        return m

    def reset(self, name: str, rebase: float | None = None) -> None:
        """`name`'s clock begins again (the device restarted): a new ClockModel at its next use; `rebase`: its own from now on (a device
        that tells its restarts need not take a late sample for one)."""
        self._by.pop(name, None)
        if rebase is not None:
            self._rebase[name] = rebase

    def __contains__(self, name: str) -> bool:
        return name in self._by

    def items(self) -> list[tuple[str, ClockModel]]:
        return list(self._by.items())
