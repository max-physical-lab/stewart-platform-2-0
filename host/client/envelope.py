"""The one shape of a command's end, for a program that reads it (host/client/cli.py prints it; docs/bringup.md names it).

stdout carries exactly one JSON document, at the end of every command:

    {"ok": true,  "verb": "move", "result": {…}, "state": {…digest…}}
    {"ok": false, "verb": "move", "error": {"code": "refused", "message": "…", "re": "move", "cause": "state_not_allowed"}, "state": {…}}

`error.cause` is the hub's own stable code for a refusal when it gave one (host/safety/powerrules.py: tripped, not_clearable, qok_bad, …).
`error.job` is the id of the Move refused, or under way when the command was cut off (no connection, timeout, interrupted): `job <id>` says what
became of it.

What is printed is its short form (host/client/brief.py); `--full` on any command prints all of it.

`result` is what the verb returned (left out when it returns nothing: its effect is in `state`); `state` is host/client/digest.py's digest of
the machine as the command left it (left out when no frame came). stderr carries the one-line banner and a long command's progress, one JSON
per line. The exit code says
how it ended, so a caller can branch without reading: 0 ok, 1 the verb ran and failed (a trial that did not pass, a move that stopped short),
2 refused (the hub or the client said no: the message says why), 3 timeout (the command was sent and did not take effect in time),
4 no connection (the hub is not there, or went), 64 a usage error (argparse's own is 2: it exits before any of this), 70 internal (the client
failed in a way it did not foresee: `message` names the error), 130 interrupted (Ctrl-C: the lease is let go and the hub holds the machine where
it is; `state` says where). Whatever ends a command, stdout ends with this one document."""

from __future__ import annotations

import json
import os
import sys

from .brief import short

OK = 0
FAILED = 1
REFUSED = 2
TIMEOUT = 3
CONNECTION = 4
USAGE = 64
INTERNAL = 70
INTERRUPTED = 130
CODES = {
    "failed": FAILED,
    "refused": REFUSED,
    "timeout": TIMEOUT,
    "connection": CONNECTION,
    "usage": USAGE,
    "internal": INTERNAL,
    "interrupted": INTERRUPTED,
}


class Fail(Exception):
    """A command that ended without its effect: `code` one of CODES, `message` the one line that says why, `extra` more keys of `error`."""

    def __init__(self, code: str, message: str, result: object = None, **extra):
        super().__init__(message)
        self.code = code
        self.message = message
        self.result = result
        self.extra = extra


def success(verb: str, result: object, state: dict | None) -> dict:
    return {
        "ok": True,
        "verb": verb,
        **({} if result is None else {"result": result}),
        **({} if state is None else {"state": state}),
    }


def failure(verb: str, code: str, message: str, state: dict | None, result: object = None, **extra) -> dict:
    """`result`: what the verb had to show before it failed (a trial's checks)."""
    return {
        "ok": False,
        "verb": verb,
        "error": {"code": code, "message": message, **{k: v for k, v in extra.items() if v is not None}},
        **({} if result is None else {"result": result}),
        **({} if state is None else {"state": state}),
    }


_EMITTED = False  # a document has been printed: one command, one document (cli.main reads it)
_FULL = False  # print the whole document, not its short form


def emitted() -> bool:
    return _EMITTED


def begin() -> None:
    """A command starts (cli.main): nothing is printed yet."""
    global _EMITTED, _FULL
    _EMITTED = _FULL = False


def keep_full(full: bool) -> None:
    """The command line said `--full`: its document is printed whole."""
    global _FULL
    _FULL = full


def emit(doc: dict) -> None:
    """The document, one line on stdout; a failed one also leaves the process with its code."""
    global _EMITTED
    try:
        print(json.dumps(doc if _FULL else short(doc)), flush=True)
    except BrokenPipeError:  # (the reader had what it wanted and left: `| head`; the exit code still says how it ended)
        os.dup2(
            os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno()
        )  # (the interpreter flushes stdout once more on its way out)
    _EMITTED = True
    if not doc["ok"]:
        sys.exit(CODES.get(doc["error"]["code"], FAILED))
