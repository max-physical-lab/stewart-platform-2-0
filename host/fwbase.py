"""The G474's shared view for the type checker: what its mixins (Boot, Reads, Power, Slots/Send) use of
each other and of host/firmware.py's G474.

The firmware is one object assembled from mixins (`class G474(Boot, Reads, Power, Send)`): a mixin
reads `self.q`, `self.state`, calls `self._fail`, … that G474.__init__ or a sibling mixin defines. A
checker looking at a mixin alone sees none of them. Every mixin therefore inherits this class, which
declares them under TYPE_CHECKING: at runtime it is empty (the MRO puts it last, so no stub can shadow
the real attribute or method). A new state array or cross-mixin call goes in here as well."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import numpy as np

    from balance.can import Bus
    from balance.canbank import BusView
    from balance.plant import Plant

    from .firmware import Calibration
    from balance.tickfit import TickBank

    from .fwplay import Playout, Tick


class FwBase:
    if TYPE_CHECKING:
        # ---- constants (host/firmware.py, copied onto G474) ----
        REST: float
        SETTLE: float
        CLEAR_WAIT: float
        # ---- what G474 was built with ----
        p: Plant
        cal: Calibration | None
        speed: float
        acc: int
        N: float  # the gearbox ratio
        c: np.ndarray  # crank origin each drive, rad
        read_hz: float
        delivery: str
        pattern: int
        f5n: int
        g: float  # G474 s per plant s (its crystal)
        # ---- drives and their reads (G474.__init__, host/fwreads.py) ----
        state: str
        drives: list[str]
        bus: list[Bus] | list[BusView] | None
        wire: dict
        booted: set
        braked: bool
        en_tries: int
        q: np.ndarray
        qd: np.ndarray
        t_read: np.ndarray
        enabled: np.ndarray
        tripped: np.ndarray
        quiet: np.ndarray
        asked: np.ndarray
        asks: np.ndarray
        misses: np.ndarray
        epoch: np.ndarray
        boot: np.ndarray
        rewrites: np.ndarray
        rot: np.ndarray
        want: list
        suspect: np.ndarray
        since: np.ndarray
        k_en: np.ndarray
        # ---- the F5 stream (host/fwsend.py, host/fwslots.py) ----
        ticks: list[Tick]
        gaps: np.ndarray
        read_gaps: int
        read_at: np.ndarray
        read_slot: np.ndarray
        reply_win: np.ndarray
        send_at: np.ndarray
        slot_k: np.ndarray
        slot_t: np.ndarray
        skips: np.ndarray
        acq_t: np.ndarray
        acq_hold: np.ndarray
        held: dict  # each bus's timer frames held for a reply (host/fwsend.py)
        play: Playout
        shape: tuple | None  # the velocity-field shaping (gain, floor), None: off
        banked: bool  # the buses are the clocked bank's: the kernel may send for them
        kreads: bool  # reads as data the kernel serves and answers (host/fwreads.py _kask)
        wake: float
        # ---- the kernel's arrays (host/fwkernel.py) and the drives' tick fits (balance/tickfit.py) ----
        DF: np.ndarray
        DI: np.ndarray
        BI: np.ndarray
        KF: np.ndarray
        WR: np.ndarray
        LG: np.ndarray
        bus_k: dict
        tickbank: TickBank

        # ---- called across mixins (defined in G474 or a sibling) ----
        def _at(self, t: float, fn) -> None: ...
        def _rewake(self) -> None: ...
        def _zero_here(self, i: int, read: bool = True) -> None: ...
        def _fail(self, why: str, trip: bool = False, hold_target: bool = False) -> None: ...
        def _read(self, which: np.ndarray, truth: bool = False, reg: str | None = None) -> None: ...
        def _expect(self, legs) -> None: ...
        def _fresh(self, legs) -> bool: ...
        def _request(self, i: int, read, done, ask: int = 2, answer: int = 8, write=None) -> bool: ...
        def _tx(self, i: int, nbytes: int, fn) -> None: ...
        def _f5(self, i: int, x: float, speed: float | None = None) -> None: ...
        def _f5_all(self) -> None: ...
        def _stream(self, i: int, mid: float) -> None: ...
        def _reply(self, i: int, tr: float, nbytes: int, current: bool = True) -> None: ...
        def _expect_reply(self, i: int, tau: float) -> None: ...
        def _send_wake(self) -> float: ...
        def _acquiring(self, b) -> float: ...
        def _streaming(self) -> bool: ...
        def _sent_by_kernel(self, b, t: float) -> bool: ...
        def _logs(self, i: int, nbytes: int, fn) -> None: ...
        def _span(self, k: int, a: float, e: float) -> None: ...
