"""Every task by name: the first three live in tasks.py; later ones in a module of their own (tasks.py is near its line cap)."""

from __future__ import annotations

from . import audit, doubted, locate, recover_task, relay, tour, unknown
from .tasks import TASKS as _BASE, Task

TASKS: dict[str, Task] = {
    **_BASE,
    "recover": recover_task.TASK,
    "tour": tour.TASK,
    "unknown": unknown.TASK,
    "doubted": doubted.TASK,
    "audit": audit.TASK,
    "locate": locate.TASK,
    "relay": relay.TASK,
}
