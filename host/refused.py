"""The one refusal (P1.14b2 / P1.14e: one implementation per role). A request the machine, a page's question or a command will not carry out; the
message is the one the page shows. Optional: `code` (a power verdict's stable code: host/safety/powerrules.py, hello.powerWords) and `re` (the refused
command's type, as a client reads a server's refusal: host/client/api.py). A ValueError: a command dispatch's refusal (host/served/realcmd.py run)."""

import math
from typing import TypeGuard


class Refused(ValueError):
    def __init__(self, message: str = "", *, code: str | None = None, re: str | None = None):
        super().__init__(message)
        self.message, self.code, self.re = message, code, re


def is_number(x) -> TypeGuard[int | float]:
    """A JSON number a message may carry: int or float, finite, not a bool (what a refusal checks before reading one)."""
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)
