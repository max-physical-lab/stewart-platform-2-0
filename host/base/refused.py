"""The one refusal (one implementation per role). A request the machine, a page's question or a command will not carry out; the
message is the one the page shows. Optional: `code` (a power verdict's stable code: host/safety/powerrules.py, hello.powerWords) and `re` (the refused
command's type, as a client reads a server's refusal: host/client/api.py; a command's refusal carries its code and job to that client:
host/served/reallive.py run_command), `job` (the refused Move's id in the job journal), `detail` (what the raiser has and the message leaves out, for a
log). A ValueError: a command dispatch's refusal (host/served/realcmd.py run)."""

import math
from typing import Any, TypeGuard

# a start refused because the setpoint it is certified from did not stand (host/served/realsession.py wait_still, and the two installs that look at it
# again): for the moment, not for the move itself, so a recorder asks again (host/analysis/recdrive.py)
SETPOINT_MOVED = "setpoint_moved"


class Refused(ValueError):
    def __init__(
        self,
        message: str = "",
        *,
        code: str | None = None,
        re: str | None = None,
        job: str | None = None,
        detail: Any = None,
    ):
        super().__init__(message)
        self.message = message
        self.code = code
        self.re = re
        self.job = job
        self.detail = detail


def is_number(x: object) -> TypeGuard[int | float]:
    """A JSON number a message may carry: int or float, finite, not a bool (what a refusal checks before reading one)."""
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def is_int(x: object) -> TypeGuard[int]:
    """A JSON integer a message may carry: an int that is not a bool."""
    return isinstance(x, int) and not isinstance(x, bool)
