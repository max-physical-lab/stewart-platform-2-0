"""#1507 review R1 (contract-review): under sp2-daemon the relabel count (`RtMachine.jumps`) and the reads come from one telemetry frame, and the
keeper (host/safety/lastpose.py `_sample`) reads the count after the reads, so a pass never pairs a relabelled read with the count before it.
Paired so, the keeper would follow the relabel into its file and the next Enable would pass a whole turn off (#1507's hazard).

No daemon: a stub client hands over the frame its reader took last (`latest_telemetry`), stepped by the test, before or after the frame's
callback (`handle_telemetry`) has run."""

from __future__ import annotations

from pathlib import Path
from typing import Any, cast

import pytest

from host.base.linkvocab import LinkError
from host.link.calmodel import TURN  # one whole turn of a drive's count, in crank rad (the single definition)
from host.rtclient.machine import RtMachine
from host.rtclient.protocol import FLAG_LINK_UP, Telemetry
from host.safety import continuity as c
from host.safety.lastpose import Keeper
from tests.test_rtclient_adopt import BASE
from tests.test_rtclient_e2e import named

Q0 = (0.1, -0.1, 0.05, 0.21, -0.05, 0.15)


def _frame(q: tuple[float, ...], relabels: tuple[int, ...]) -> Telemetry:
    """A frame from a G474 at rest, off, every leg read."""
    return Telemetry(
        t_s=1.0,
        state="off",
        board_state="off",
        mode_kind="Hold",
        qok=0x3F,
        flags=FLAG_LINK_UP,
        drives=("off",) * 6,
        pose=(0.0,) * 6,
        q_cmd=q,
        q_read=q,
        theta_s=0.0,
        jitter_p50_ms=0.0,
        jitter_p99_ms=0.0,
        jitter_max_ms=0.0,
        ticks=0,
        overruns=0,
        trips=0,
        cfg=BASE.config().crc,
        t_read=(1.0,) * 6,
        board_now_s=1.0,
        board_off_s=0.0,
        link_s=1.0,
        relabels=relabels,
        fw=1,
    )


F0 = _frame(Q0, (0,) * 6)
F1 = _frame(
    tuple(q - (TURN if i == 3 else 0.0) for i, q in enumerate(Q0)), (0, 0, 0, 1, 0, 0)
)  # leg 3 relabelled down a turn


class _Reader:
    """The daemon connection's side the machine reads: the frame its reader thread took last."""

    def __init__(self, frame: Telemetry | None) -> None:
        self.connected, self.frame = True, frame

    def latest_telemetry(self) -> Telemetry | None:
        return self.frame

    def unread(self) -> bool:
        return False


class FrameFed(RtMachine):
    """An opened RtMachine whose daemon connection is a `_Reader` the test steps."""

    def __init__(self, frame: Telemetry) -> None:
        super().__init__("stub", BASE, named(Path("/nonexistent/sp2-daemon")))
        self.reader = _Reader(frame)
        self._client = cast(Any, self.reader)

    def _call_rpc(self, cmd: str, params: dict[str, Any] | None = None) -> str:
        return "ok"  # (the keeper's reference sends: no daemon to hold them)


def test_the_relabel_count_comes_from_the_frame_the_reads_come_from():
    m = FrameFed(F0)
    m.handle_telemetry(F0)
    assert m.jumps == 0
    m.reader.frame = F1  # the reader took the relabelled frame; its callback has not run yet
    assert m.status().q[3] == pytest.approx(F1.q_read[3])
    assert m.jumps == sum(F1.relabels) == 1, (
        "the count lags the reads: a pass could pair the relabelled read with the count before it"
    )
    m.handle_telemetry(F1)
    assert m.jumps == 1
    m.reader.frame = None  # no frame (the connection gone): the most counted, never less
    assert m.jumps == 1


class SwitchAfterFirstRead(FrameFed):
    """The reader takes F1 right after the first of a pass's two reads (the reads, the count), whichever comes first: a pass that reads
    the count first pairs F0's count with F1's relabelled reads."""

    switch_to: Telemetry | None = None

    def _switch(self) -> None:
        if self.switch_to is not None:
            self.reader.frame, self.switch_to = self.switch_to, None

    def status(self):
        s = super().status()
        self._switch()
        return s

    @property
    def jumps(self) -> int:
        n = super().jumps
        self._switch()
        return n


def test_a_keeper_pass_reads_the_count_after_the_reads_and_never_follows_a_relabel_into_its_file(tmp_path):
    m = SwitchAfterFirstRead(F0)
    m.handle_telemetry(F0)
    path = str(tmp_path / "last_pose.json")
    keeper = Keeper(cast(Any, m), path)  # (untyped, as the served session hands its machine over)
    keeper.seed(m.calib, 1)
    frame = keeper.frame()
    seeded = c.read_last_pose(path, frame)
    assert seeded is not None and seeded.q[3] == pytest.approx(Q0[3])
    m.switch_to = F1
    keeper.housekeep(flush=True)  # a pass that would write now if it followed
    last = c.read_last_pose(path, frame)
    assert last is not None
    assert last.q[3] == pytest.approx(Q0[3]), (
        f"the keeper followed the relabelled read {F1.q_read[3]:.4f} into its file: Enable would pass a whole turn off"
    )


def test_a_machine_opens_one_daemon_only():
    """A second daemon counts relabels from 0, so a count the keeper holds could come back and a relabel be followed: a relink builds a
    new machine (host/served/relink.py), and this one refuses a second open before it spawns anything."""
    m = RtMachine("stub", BASE, named(Path("/nonexistent/sp2-daemon")))
    with pytest.raises(LinkError, match="rtcore open failed"):
        m.open()  # (no daemon binary: this open fails, after it counted)
    with pytest.raises(LinkError, match="opens once"):
        m.open()
