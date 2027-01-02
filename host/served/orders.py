"""The Stewart's orders to the daemon (hwc.serve.machine.orders.Orders): a stream goes in with the cone it was certified in, its
crank zeros are told when they differ by half an encoder count, and a camera recovery's path is played only while its permission is
renewed (host/cal/zerogate.py arm_home_recovery)."""

from __future__ import annotations

import math
import time
from collections.abc import Callable
from typing import TYPE_CHECKING, Any, cast

from hwc.motor.conn import RpcTicket, RtClient, RtError
from hwc.serve.machine.orders import ANSWER_S, Orders
from hwc.serve.refused import Refused

from host.base.policyhooks import Coned
from host.link.calmodel import same_zeros
from host.rules import zeros

if TYPE_CHECKING:
    from host.rtclient.machine import RtMachine

    from .rtrun import RtRunner


class RtOrders(Orders):
    def __init__(self, runner: RtRunner) -> None:
        super().__init__(runner)
        self._expiry = 0.0  # until when a camera recovery is permitted, as the daemon was last told (monotonic s)
        self._renewal: RpcTicket | None = None

    @property
    def _machine(self) -> RtMachine:
        return cast("RtMachine", self._r.machine)

    def resume(self, mode: Any) -> None:
        self._machine.resume_motion(mode.cone if isinstance(mode, Coned) else None)

    def same_zeros(self, a: tuple[float, ...] | None, b: tuple[float, ...] | None) -> bool:
        return same_zeros(a, b)

    def guarded_path(self, mode: Any) -> bool:
        return zeros.recovering(mode)

    def starter(self, mode: Any, path: int) -> Callable[[RtClient], RpcTicket]:
        if not zeros.recovering(mode):
            return super().starter(mode, path)
        until = self._permitted_until(mode)
        return lambda client: self._permit(mode, path, "start_recovery", until)

    def tend(self, mode: Any, path: int) -> None:
        if zeros.recovering(mode):
            self._renew(mode, path)

    def _put(self, mode: Any, path: int | None) -> None:
        super()._put(mode, path)
        self._renewal = None

    # ---- a camera recovery's permission (host/cal/zerogate.py arm_home_recovery): the daemon plays its path only while it is renewed ----

    def _permitted_until(self, mode: Any) -> float:
        """Until when the camera's evidence permits the recovery `mode` (monotonic s); Refused once it no longer does."""
        try:
            why = "its check is missing" if mode.recovery_check is None else mode.recovery_check()
            until = None if why or mode.recovery_deadline is None else mode.recovery_deadline()
        except Exception as e:  # noqa: BLE001 a failed check never permits motion
            why, until = f"camera recovery check failed: {type(e).__name__}: {e}", None
        if why or until is None or not math.isfinite(until) or until <= time.monotonic():
            raise Refused(why or "the camera's authorization for recovery expired during the check")
        return until

    def _permit(self, mode: Any, path: int, cmd: str, until: float) -> RpcTicket:
        """The start or a renewal, written only while the proof the move was admitted under still holds (RtMachine.proven_send)."""
        with self._machine.proven_send(mode.recovery_epoch) as client:
            sent = client.begin_rpc(cmd, {"traj_id": path, "expires_at": until}, ANSWER_S)
        self._expiry = until
        return sent

    def _renew(self, mode: Any, path: int) -> None:
        if mode.t0 is None:  # (its start is not answered: the daemon plays it no longer than that start permits)
            return
        try:
            until = self._permitted_until(mode)
            if self._renewal is not None and not self._renewal.answered():
                return
            self._renewal = None
            if until > self._expiry:
                self._renewal = self._permit(mode, path, "renew_recovery", until)
        except (RtError, Refused) as e:
            zeros.end_turns_proven(self._machine)
            mode.dropped = f"recovery_ended: {e}"
            self._say("recovery_ended", why=str(e))
            self.hold()
