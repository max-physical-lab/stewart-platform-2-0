"""Have the bench for a while: `python -m host.client.keeper [--why W] [--id NAME] [--scope motion] [--hub real] [-- CMD ...]`, what `jobdesk real` runs.

It takes the hold on the hub (host/session/holding.py), renews it, and lets it go when it ends, on every way out it can run (the command's end whatever its status, an error, a TERM): the machine holds where it is,
and the keeper asks the hub's idle park to wind it down now (`park --after 0`, host/served/idlepark.py: the park pose, then released), not after its long wait. The hub is the one owner of that:
a fault, a Stop with the drives on or a refused park are not wound down, and the keeper prints why (`park.why_not`). A keeper that cannot run (kill -9) leaves a hold
that runs out: the hub counts that a fault (#953), holds power where the machine stands and says so (`park.why_not`). `--scope motion`: what
runs under the hold may send the motion, observe and routine verbs only (the verb table's `scope`; a refused verb is an answer, not a crash). With a command it runs
it with SP2_HOLD set, so everything the command starts is the holder; the hold lives as long as the command. Without one it prints the id to
export and holds for `--for`, or until it is stopped (cancel its task) or 10 min pass with no command of the holder's.

A hold that ran out while the command runs is taken again. When the hub refuses that, or a person took the machine over (the hub's `taken_over`), the
keeper says why, ends the command and what runs under it (`_end_all`), and exits REFUSED, as it does when it is not granted the bench to begin with. A
machine a person took over is theirs: it is neither let go nor wound down here."""

from __future__ import annotations

from host.session.holding import HOLDS as holding
from hwc.serve.control import holdrecord
import argparse
import contextlib
import getpass
import os
import signal
import subprocess
import sys
import time
import uuid

import psutil

from core import paths
from host.client import api
from hwc.serve.verbs import SCOPES


RENEW_S = holdrecord.TTL_S / 3
RETRY_S = 10.0  # s between asks while somebody else has the bench (outside the queue: the queue itself gives one holder at a time)
ANSWER_S = 10.0  # s the wind-down waits for the hub's word: the next task of the bench waits for this process to end
END_S = 30.0  # s a command that lost the bench has to clean up (tools/safeexit.sh asks the hub for up to 10 s) before it is killed


def say(text: str) -> None:
    print(f"bench: {text}", file=sys.stderr, flush=True)


class Keeper:
    def __init__(self, url: str, why: str, who: str, scope: str = holdrecord.FULL):
        self.url = url
        self.why = why
        self.who = who
        self.scope = scope
        self.client: api.Client | None = None

    def ask(self, **msg) -> None:
        """One `hold` command, over a connection made anew when the last one went (the hub was restarted: the record outlives it)."""
        try:
            if self.client is None:
                self.client = api.Client(self.url, who=self.who)
            self.client.ask({"type": "hold", **msg})
        except api.Refused:
            raise
        except Exception:
            self.close()
            raise

    def take(self, wait_s: float) -> None:
        end = time.monotonic() + wait_s
        while True:
            try:
                return self.ask(why=self.why, who=self.who, scope=self.scope)
            except api.Refused as e:
                if e.code == holdrecord.TAKEN_OVER or time.monotonic() >= end:
                    raise
                say(f"waiting: {e}")
                time.sleep(RETRY_S)

    def renew(self) -> bool:
        """False when the hold is gone (it ran out); a person's takeover raises. A hub that does not answer is tried again at the next beat."""
        try:
            self.ask(action="renew")
        except api.Refused as e:
            if e.code == holdrecord.TAKEN_OVER:
                raise
            say(f"the hold is gone: {e}")
            return False
        except Exception as e:  # noqa: BLE001 the hub is down or restarting: the record carries the hold until it is back
            say(f"the hub does not answer ({type(e).__name__}: {e}); trying again")
        return True

    def release(self) -> bool:
        """False: a person took the machine over meanwhile, and what it does next is theirs."""
        try:
            self.ask(action="release")
        except Exception as e:  # noqa: BLE001 it runs out by itself in TTL_S
            if isinstance(e, api.Refused) and e.code == holdrecord.TAKEN_OVER:
                say(str(e))
                return False
            say(f"not released ({type(e).__name__}: {e}); it runs out in {holdrecord.TTL_S:.0f} s")
        finally:
            self.close()
        return True

    def wind_down(self) -> None:
        """Ask the idle park to wind the machine down now (`park --after 0`), and say what the hub answers: that it will, or why not. Without an
        answer it says that this is not known: the command stays in the hub's queue and outlives this connection (the verb table's `only_ends`)."""
        asked = False
        try:
            if self.client is None:
                self.client = api.Client(self.url, who=self.who)
            self.client.claim()
            if self.client.frame(fresh=True)["host"]["power"]["state"] == "off":
                say("the drives are off already: nothing to wind down")
                return
            asked = True
            park = self.client.ask({"type": "park", "after": 0}, ANSWER_S, stir=False)
        except api.Refused as e:
            say(f"the machine is NOT wound down: {e}")
        except Exception as e:  # noqa: BLE001 said, not swallowed: the hold has been let go
            say(
                f"it is NOT KNOWN whether the machine is wound down: the hub did not answer `park --after 0` ({type(e).__name__}: {e}). Behind a command "
                "that still runs there, it is taken once that ends, unless somebody else takes the machine first; else the idle park's own wait does it "
                "(`park` in the frames says which)"
                if asked
                else f"not asked to wind the machine down ({type(e).__name__}: {e}); the machine holds where it is until the idle park takes it (its own wait, `park` in the frames)"
            )
        else:
            why = park.get("why_not") if isinstance(park, dict) else None
            say(f"the machine is NOT wound down: {why}" if why else f"winding the machine down now (park: {park})")
        finally:
            self.close()

    def close(self) -> None:
        if self.client is not None:
            self.client.close()
            self.client = None


def _end_all(child: subprocess.Popen) -> None:
    """End the command and every process that descends from it in its session: a shell that is told to end leaves its foreground program running, and no one
    else ends that program here (jobdesk ends the whole tree only of a task it is told to kill). What has a session of its own is left to finish: that is
    how a firmware write keeps its caller's end from cutting it (tools/fw-flash.sh, #954). A process whose parent has ended is not found."""
    tree, session = [], _session(child.pid)
    with contextlib.suppress(psutil.NoSuchProcess):
        root = psutil.Process(child.pid)
        tree = [root, *(p for p in root.children(recursive=True) if _session(p.pid) == session)]
    for p in tree:
        with contextlib.suppress(psutil.NoSuchProcess):
            p.terminate()
    for p in psutil.wait_procs(tree, timeout=END_S)[1]:
        with contextlib.suppress(psutil.NoSuchProcess):
            p.kill()
    child.wait()


def _session(pid: int) -> int | None:
    """The process's session; None: it has ended."""
    try:
        return os.getsid(pid)
    except ProcessLookupError:
        return None


def _keep(keeper: Keeper, child: subprocess.Popen | None, end: float) -> int:
    """Renew the hold until the command ends (its exit status), or without one until `end`."""
    while True:
        if child is not None:
            try:
                return child.wait(RENEW_S)
            except subprocess.TimeoutExpired:
                pass
        elif time.monotonic() >= end:
            return 0
        else:
            time.sleep(RENEW_S)
        if not keeper.renew():
            if child is None:
                return holdrecord.REFUSED
            keeper.take(0)  # the command is still running: the bench again, unless another has it (refused)


def _under_hold(keeper: Keeper, command: list[str], hold_id: str, minutes: float) -> int:
    """Run `command` under the hold just taken (none: say the id to export, for `minutes`), and end the hold with it, whatever ends it -> the exit status
    (REFUSED: the bench was lost)."""
    child, lost = None, False
    try:
        if command:
            child = subprocess.Popen(command)
        else:
            print(f"export {holding.env}={hold_id}", flush=True)
        return _keep(keeper, child, time.monotonic() + minutes * 60)
    except api.Refused as e:
        signal.signal(
            signal.SIGTERM, signal.SIG_IGN
        )  # the command is being ended, within END_S: a TERM has nothing to add and would lift that limit
        lost = e.code == holdrecord.TAKEN_OVER
        say(f"{e}{'' if child is None else '; the command is ended'}")
        if child is not None:
            _end_all(child)
        return holdrecord.REFUSED
    finally:
        if child is not None and child.poll() is None:
            child.terminate()
            child.wait()
        if lost:
            keeper.close()
        elif keeper.release():
            keeper.wind_down()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="python -m host.client.keeper", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    # (not required: `jobdesk real --why` is jobdesk's own label and does not reach the task's command)
    ap.add_argument("--why", help="what the bench is for (shown to whoever is refused; default: the command)")
    ap.add_argument(
        "--id",
        help="the hold's id, chosen by the caller: an interactive window (`jobdesk real --id NAME`) knows it before it is granted",
    )
    ap.add_argument(
        "--scope",
        choices=SCOPES,
        default=holdrecord.FULL,
        help="which verbs what runs under the hold may send: motion = the motion, observe and routine verbs (a refused verb is a result)",
    )
    ap.add_argument("--who", default=os.environ.get("SP2_WHO") or getpass.getuser())
    ap.add_argument("--hub", default="real", help="a hub's name in deploy/ops.json, or its URL")
    ap.add_argument("--for", dest="minutes", type=float, default=45.0, help="minutes an interactive hold lasts")
    ap.add_argument("--wait", type=float, default=10.0, help="minutes to wait for a bench somebody else has")
    ap.add_argument("command", nargs="*", help="run it as the holder (after --)")
    args = ap.parse_args(argv)
    hold_id = args.id or os.environ.get(holding.env) or uuid.uuid4().hex[:12]
    os.environ[holding.env] = hold_id  # (the client's URL names it, and so do the command's)

    def stop(signum, _frame):
        # once: a TERM to the task's whole tree (jobdesk kill, felix-run's cancel) reaches this process twice, since `uv run` passes its own
        # on; the second cut the release short and the hold ran out, a fault (#1171: 9 of 10 releases lost to a group TERM, 0 of 10 to one)
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        raise SystemExit(128 + signum)

    signal.signal(signal.SIGTERM, stop)
    why = args.why or " ".join(args.command)[:120] or "an interactive window"
    keeper = Keeper(args.hub if "://" in args.hub else paths.url(args.hub), why, args.who, args.scope)
    try:
        keeper.take(args.wait * 60)
    except api.Refused as e:
        say(str(e))
        return holdrecord.REFUSED
    except OSError as e:  # (aiohttp's "cannot connect" is one)
        say(f"no hub at {keeper.url}: {e}")
        return 1
    return _under_hold(keeper, args.command, hold_id, args.minutes)


if __name__ == "__main__":
    sys.exit(main())
