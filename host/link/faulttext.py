"""The link log's fault text (#904). A state change is a row (a fault takes its snapshot); the same state with a changed fault text is a row too: the G474
appends the drives' own readings a few ms after the fault (fw_say: leg n: 0x35 crank .. 0x39 error .., the 'same bytes' count), and the state did not change."""

from __future__ import annotations

from typing import Any

from host.link import wire

FAULT_TEXT_ROWS = 16  # fault_text rows per state (a fault text the G474 keeps rewriting is not a flood)


class FaultText:
    def __init__(self) -> None:
        self.last: str | None = None  # the fault text of the last STATUS
        self.rows = 0  # the fault_text rows this state has written

    def seen(self, text: str | None) -> str | None:
        """Takes this STATUS's text; returns the last one's."""
        old, self.last = self.last, text
        return old

    def log(self, m: wire.StatusMsg, old_state: str | None, old_fault: str | None, log: Any, watch: Any) -> None:
        st = m.status
        if st.state != old_state:
            self.rows = 0
            log.add("state", state=st.state, was=old_state, drives=list(st.drives), fault=st.fault)
            if st.state == "fault":
                watch.snapshot("fault", was=old_state, drives=list(st.drives), fault=st.fault, qok=m.qok, ack=m.ack)
        elif st.fault and st.fault != old_fault and self.rows < FAULT_TEXT_ROWS:
            self.rows += 1
            log.add("fault_text", state=st.state, fault=st.fault)
