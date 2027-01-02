"""The Stewart a hub serves: the daemon machine (daemonmachine.py) with its calibration and the turns proof, its ESP, light and fan, and what
only a tilting plate's daemon tells."""

from __future__ import annotations

import contextlib
from dataclasses import replace
import threading
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import numpy as np

from core import paths, threadqos
from kin.tilt import TiltCone
from hwc.motor.rate import HOST_HZ
from hwc.motor import wire
from host.link.calmodel import Calib
from hwc.motor.linkwatch import LinkWatch
from hwc.motor.clock import Clock
from host.base.machines import STEWART
from hwc.motor.eventlog import EventLog
from hwc.motor.linkvocab import LinkError, MpwrState
from host.machine import espaux, espota
from host.machine.machine import check_enable, enable_held_refusal
from host.sense.imumount import RANGE as IM_RANGE

from hwc.motor.conn import RtClient, RtError
from hwc.motor.daemonmachine import DaemonMachine
from hwc.motor.daemonbin import Binary
from hwc.motor.health import TELEM_DROPPED, HealthFeed
from .platerows import PlateRows
from .turnsproof import TurnsProof
from hwc.motor.linkvocab import MPWR_QUERY, NO_TURN, config_crc


def _cfg_patch(calib: Calib, q_ref: tuple[float | None, ...] | None = None) -> dict[str, Any]:
    return {
        "addr": [*map(int, calib.legmap)],
        "sign": [*map(int, calib.sign)],
        "turns": [*map(int, calib.turns)],
        "current": [*map(int, calib.current_ma)],
        "q_ref": None if q_ref is None else [None if (x is None or not np.isfinite(x)) else float(x) for x in q_ref],
    }


def _calib_to_daemon_config(
    calib: Calib,
    link_timeout_s: float | None,
    q_ref: tuple[float | None, ...] | None = None,
    adoptable: frozenset[int] = frozenset(),
) -> dict[str, Any]:
    cfg = _cfg_patch(calib, q_ref)
    if calib.expected_fw is not None:
        cfg["expected_fw"] = int(calib.expected_fw)
    if link_timeout_s is not None:
        cfg["link_timeout_s"] = float(link_timeout_s)
    if adoptable:
        cfg["adoptable"] = [int(x) for x in sorted(adoptable)]
    return cfg


def resume_params(cone: TiltCone | None) -> dict[str, Any] | None:
    """`resume_motion`'s parameters: the tilt cone the new motion is certified for (the daemon's ConeSpec), or none."""
    if cone is None:
        return None
    return {
        "cone": {
            "home": [*map(float, cone.home[:3])],
            "pivot": [*map(float, cone.pivot)],
            "cap_deg": float(cone.cap_deg),
        }
    }


class RtMachine(DaemonMachine):
    enable_check: Callable[[], None] | None = None
    hold_enable: str | None = None
    zeros_unverified: str | None = None
    _adoptable = frozenset[int]()

    @property
    def adoptable(self) -> frozenset[int]:
        """The config CRCs the G474 may keep with no CONFIG written over them (a calibration journal's pending ORIGIN: machsel passes it,
        reconcile settles it). sp2-daemon owns the set (#1348): it is the spawn config's before open, and a change after open is sent to
        the daemon (`adoptable`), so realsession's clearing after reconcile reaches the one place that acts on it."""
        return self._adoptable

    @adoptable.setter
    def adoptable(self, crcs: frozenset[int]) -> None:
        if self._client is not None:
            self._call_rpc("adoptable", {"crcs": [int(x) for x in sorted(crcs)]})
        self._adoptable = frozenset(crcs)

    boot_ref: Callable[[Calib], tuple[float | None, ...] | None] | None = None
    # the reference sp2-daemon holds for every CONFIG it writes (the handshake's, a resend after a G474 reboot), as last sent; None: unknown
    _ref_sent: tuple[float | None, ...] | None = None

    def __init__(
        self,
        device: str,
        calib: Calib,
        binary: Binary,
        clock: Clock | None = None,
        log: EventLog | None = None,
        rate_hz: float = HOST_HZ,
        link_timeout: float | None = None,
        rig_path: Path | None = None,
    ) -> None:
        clock = clock or Clock()
        log = log or EventLog(None, clock)
        drops = (TELEM_DROPPED, ("tube_overflow", "the daemon's tube chain had no room for a certified target"))
        self._plate = PlateRows(log)
        super().__init__(
            device,
            binary,
            STEWART.n,
            clock,
            log,
            HealthFeed(log, clock, LinkWatch(log, STEWART.ratio), wire.HealthMsg, drops),
            self._plate,
            rate_hz,
            link_timeout,
            rig_path or (paths.ASSETS / "rig.json"),
            threadqos.raised,
        )
        self._ref_lock = (
            threading.Lock()
        )  # one reference computed and sent at a time: an older one never lands after a newer one
        self.turns_proof = TurnsProof()  # (host/rules/zeros.py TurnsProvenHolder)
        self.calib = calib

    @property
    def expect(self) -> int:
        return int(config_crc(self.calib.legmap, self.calib.sign, self.calib.turns, self.calib.current_ma))

    @property
    def msg(self) -> wire.StatusMsg | None:
        """The G474's status as the daemon streams it; `cfg` and `fw` are the config CRC and the firmware id the board reports, never the
        host's `expect` (#1331) or a placeholder (#1860). None while the link is down."""
        s = self._snap()
        return (
            None
            if (s is None or not s.link_up)
            else wire.StatusMsg(s.ticks & 0xFFFF, self.to_status(s), s.fw, s.cfg, s.ticks & 0xFFFF, 0, s.qok)
        )

    def _spawn_config(self) -> dict[str, Any]:
        ref = self._ref_sent = self._ref(self.calib)
        return _calib_to_daemon_config(self.calib, self._link_timeout, ref, self.adoptable)

    def _handlers(self) -> dict[str, Callable[[dict[str, Any]], None]]:
        return {**super()._handlers(), "tube_exit": self._plate.tube_exit, "gyro_blind": self._plate.gyro_blind}

    def power(self, action: str, leg: int | None = None) -> None:
        if action != "enable":
            self.turns_proof.end()  # any power command but Enable ends the state (host/rules/zeros.py)
        if action == "enable":
            check_enable(self)
            # Enable is not gated by the zeros: an enabled machine holds where its cranks are, read off the encoders (#1559). The zeros gate
            # motion (host/cal/zerogate.py drive_gate). An owed ORIGIN (owed=None here) is sp2-daemon's refusal: it refuses Enable unless the
            # board reports the expected config (serial_handshake.rs enable_refusal, #1348)
            if why := enable_held_refusal(self.qok, None):
                raise ValueError(why)
        super().power(action, leg)

    def motor_power(self, level: int) -> MpwrState:
        if (
            level != MPWR_QUERY
        ):  # the supply's switch ends the turns-proven state; asking the supply does not (host/rules/zeros.py)
            self.turns_proof.end()
        return super().motor_power(level)

    def hear(self, meter: Any) -> None:
        """The ESP's lines into `meter` from here on. The hub asks for the IMU's ranges once itself: the daemon asks as it connects to the board
        and not again while the stream runs, and that answer may have come before this hub listened. The rest window's own ask (host/calrun/tiltwatch.py read_texts) comes too
        late for a tape begun before the first look: a SIM tape without `imu_cfg` is read at the reset ranges, half the scale (imutape.py `_begin`)."""
        self.link.on_aux = espaux.Heard(meter)
        with contextlib.suppress(ValueError):  # (no ESP behind the G474: no samples to read the ranges of)
            espaux.put(self.link, IM_RANGE.command)

    @contextlib.contextmanager
    def proven_send(self, epoch: int) -> Iterator[RtClient]:
        """Yields the daemon client for one recovery lease write (start or renewal) made inside the block. Raises Refused when the
        turns-proven state the move was admitted under (`epoch`) has ended, and RtError when the client is not connected. The write is made
        under the proof's lock, so a caller that ends the state waits for the write, which never waits itself (conn.py `_send_raw`). Await the reply
        after the block, not inside it: the reply is read on the rx thread, which may end the state."""
        with self.turns_proof.held(epoch):
            client = self.client
            if client is None or not client.connected:
                raise RtError("sp2-daemon IPC not connected")
            yield client

    @property
    def calib(self) -> Calib:
        """This machine's calibration. A new one moves the CONFIG's reference too (its frame, its home): `refresh_ref`."""
        return self._calib

    @calib.setter
    def calib(self, new: Calib) -> None:
        self._calib = new
        self.refresh_ref()

    def _ref(self, calib: Calib) -> tuple[float | None, ...]:
        """The reference a CONFIG under `calib` carries (#517): the keeper's last pose in its frame, else home."""
        return tuple((self.boot_ref(calib) if self.boot_ref else None) or calib.home_crank())

    def refresh_ref(self) -> None:
        """sp2-daemon writes CONFIG on its own (the handshake, a resend to a board that lost its config: a G474 reboot), so it holds the
        reference those carry, and the host sends it again whenever it moves: a new calibration, and each pose the keeper writes
        (host/safety/lastpose.py `RefHolder`). The daemon derives nothing from the board's reads: after a relabel they are a whole turn off and
        the keeper's reference is not (#1513). Unopened: the spawn config carries it. A refused or lost send is logged (`q_ref_failed`)
        and sent again at the next move; the daemon then keeps the last one it took."""
        if self._client is None:
            return
        with self._ref_lock:
            ref = self._ref(self.calib)
            if ref == self._ref_sent:
                return
            try:
                self._call_rpc("q_ref", {"q_ref": _cfg_patch(self.calib, ref)["q_ref"]})
            except (ValueError, LinkError) as e:
                self._ref_sent = None
                self.log.add("q_ref_failed", why=str(e))
                return
            self._ref_sent = ref

    def origin(self, turns: dict[int, int], origin: dict[str, Any] | None = None) -> None:
        if not turns or any(
            not 0 <= i < len(self.calib.turns) or type(k) is not int or abs(k) > 500 for i, k in turns.items()
        ):
            raise ValueError(f"origin: invalid turns {turns!r}")
        new = replace(self.calib, turns=tuple(turns.get(i, k) for i, k in enumerate(self.calib.turns)))
        # a lost reply can follow an applied ORIGIN, and the host's turns are written with it (host/rules/zeros.py)
        with self.turns_proof.writing():
            # the row the ORIGIN writes: the turns, the CRC the board is to
            # hold after it, and who asked (`origin`: host/cal/calstore.py origin_of), so the event log says who moved a zero (#1526). No
            # wire seq: the daemon numbers the frame. Only with a client: an ORIGIN that cannot go out has no row (Python's _require_live first).
            self._require_client()
            self.log.add("origin", turns=dict(turns), cfg=new.config().crc, **(origin or {}))
            try:
                text = self._call_rpc(
                    "origin", {"turns": [turns.get(i, NO_TURN) for i in range(len(self.calib.turns))]}
                )
            except ValueError as e:
                # the G474's refusal: the zero did not move, and the log says so after the row above (the reply row)
                self.log.add("reply", action="origin", ok=False, text=str(e))
                raise
            # (a lost reply, LinkError, has no reply row: whether it applied is not known)
            self.log.add("reply", action="origin", ok=True, text=text)
            self.calib = new

    def set_calib(self, new: Calib) -> None:
        """Publish only after the daemon acknowledges the change. A lost reply can follow an applied ORIGIN."""
        # the bracket covers the daemon's turns and zero, and the host's publish (host/rules/zeros.py)
        with self.turns_proof.writing():
            try:
                ref = self._ref(new)
                if tuple(new.turns) != tuple(self.calib.turns) and self.qok == 0x3F:
                    self._call_rpc("origin", {"turns": [int(k) for k in new.turns]})
                self._call_rpc("config", {"cfg": _cfg_patch(new, ref)})
            except (ValueError, LinkError) as e:
                # Never assume an RPC failure means nothing changed on the board. Do not retry a partial relabel.
                self._ref_sent = None
                self.hold_enable = f"cal_pending: daemon calibration not confirmed ({e})"
                raise ValueError(self.hold_enable) from e
            # not `ref`: a keeper send computed under the old calibration may land after this CONFIG; the setter's send, behind it on
            # `_ref_lock`, is then the last word (#1513 review)
            self._ref_sent = None
            self.calib = new

    def adopt(self, calib: Calib) -> bool:
        """Take `calib` as this machine's calibration iff the G474 reports its CRC: an ORIGIN it applied before the host could write it down
        (host/calrun/reconcile.py). sp2-daemon checks the board's latest STATUS and, on a match, expects the whole config, its q_ref as
        set_calib gives it, writing no CONFIG (the firmware refuses one unless OFF or BOOTING); if the board later loses it, the daemon's
        CONFIG restores the adopted turns, not the old ones (#1331). False when the board holds another config: the daemon's expected config
        and this machine's calibration stay as they were and the daemon's reason is logged (`adopt_refused`), but the turns proof is void
        even then, as for any turns write (`TurnsProof.writing`, set_calib's rule, host/rules/zeros.py). A link failure raises (LinkError): it
        says nothing about the board's config."""
        # the bracket covers the daemon's turns and the host's publish, as set_calib's (host/rules/zeros.py)
        with self.turns_proof.writing():
            ref = self._ref(calib)
            try:
                self._call_rpc("adopt", {"cfg": _cfg_patch(calib, ref)})
            except ValueError as e:
                self.log.add("adopt_refused", want=f"{calib.config().crc:#010x}", reason=str(e))
                return False
            # not `ref`: a keeper send computed under the old calibration may land after this CONFIG; the setter's send, behind it on
            # `_ref_lock`, is then the last word (#1513 review)
            self._ref_sent = None
            self.calib = calib
        return True

    def config_ref(self, q_ref: dict[int, float]) -> None:
        n = len(self.calib.turns)
        if not q_ref or any(not 0 <= i < n for i in q_ref):
            raise ValueError(f"config q_ref: invalid {q_ref!r}")
        try:
            self._call_rpc("config", {"cfg": _cfg_patch(self.calib, tuple(q_ref.get(i) for i in range(n)))})
        finally:
            # that CONFIG names these legs once; the daemon's later ones name the keeper's reference again (`refresh_ref`)
            self._ref_sent = None
            self.refresh_ref()

    def esp(self, text: str, wait: float = 0.5) -> dict[str, Any]:
        return espaux.send(self.link, text, wait)

    def esp_lines(self, n: int = 20) -> list[dict[str, Any]]:
        return espaux.recent(self.link, n)

    def esp_flash(self, image: bytes) -> dict[str, Any]:
        """A firmware image to the ESP32-C3 through the daemon's AUX path, booted and confirmed (espota.flash; the `esp flash` verb)."""
        return espota.flash(self.link, image)

    def light(self, level: int) -> wire.LightState:
        f = self._kv("light", {"level": int(level)})
        self._kv_require("light", f, "level")
        return wire.LightState(level=int(f["level"]), seq=0)

    def fan(self, level: int) -> wire.FanState:
        f = self._kv("fan", {"level": int(level)})
        self._kv_require("fan", f, "level", "pm", "duty", "kick")
        return wire.FanState(int(f["level"]), int(f["pm"]), int(f["duty"]), self._kv_bool("fan", f, "kick"), 0)

    def resume_motion(self, cone: TiltCone | None = None) -> None:
        """A new motion's explicit request (SC3, #1199): the daemon writes the MOTION that ends the hold, naming the hold its latest HEALTH says
        (no hold: nothing is written). RtRpcRefused: the G474 refused it, so the hold stands. `cone`: the motion is a stream certified for that whole
        cone, which the daemon follows it in at once instead of along its chords (rtcore machines/stewart/core/region.rs, #1888)."""
        self._require_client().rpc("resume_motion", resume_params(cone), timeout_s=1.0)
