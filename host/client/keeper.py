"""Have the bench for a while: `python -m host.client.keeper [--why W] [--id NAME] [--scope motion] [--hub real] [-- CMD ...]`, what `jobdesk real` runs.

It takes the hold on the hub (host/session/holding.py), renews it, and lets it go when it ends, on every way out it can run (the command's end whatever its status, an error, a TERM): the machine holds where it is,
and the keeper asks the hub's idle park to wind it down now (`park --after 0`, host/served/idlepark.py: the park pose, then released), not after its long wait. The hub is the one owner of that:
a fault, a Stop with the drives on or a refused park are not wound down, and the keeper prints why (`park.why_not`). A keeper that cannot run (kill -9) leaves a hold
that runs out: the hub counts that a fault (#953), holds power where the machine stands and says so (`park.why_not`). `--scope motion`: what
runs under the hold may send the motion, observe and routine verbs only (the verb table's `scope`; a refused verb is an answer, not a crash). With a command it runs
it with SP2_HOLD set, so everything the command starts is the holder; the hold lives as long as the command. Without one it prints the id to
export and holds for `--for`, or until it is stopped (cancel its task) or 10 min pass with no command of the holder's.

A hold that ran out while the command runs is taken again. One a person took the machine over from (`claim.take`, the hub's `taken_over`) is not: the keeper
says so, ends the command and its descendants of the same session, and exits REFUSED; the machine is the person's, so it is neither let go nor wound down here."""

from __future__ import annotations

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
from host.contract.verbs import SCOPES
from host.session import holding

RENEW_S = holding.TTL_S / 3
RETRY_S = 10.0  # s between asks while somebody else has the bench (outside the queue: the queue itself gives one holder at a time)
END_S = 30.0  # s a command that lost the bench has to clean up (tools/safeexit.sh asks the hub for up to 10 s) before it is killed


def say(text: str) -> None:
    print(f"bench: {text}", file=sys.stderr, flush=True)


class Keeper:
    def __init__(self, url: str, why: str, who: str, scope: str = holding.FULL):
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
                if e.code == holding.TAKEN_OVER or time.monotonic() >= end:
                    raise
                say(f"waiting: {e}")
                time.sleep(RETRY_S)

    def renew(self) -> bool:
        """False when the hold is gone (it ran out); a person's takeover raises. A hub that does not answer is tried again at the next beat."""
        try:
            self.ask(action="renew")
        except api.Refused as e:
            if e.code == holding.TAKEN_OVER:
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
            if isinstance(e, api.Refused) and e.code == holding.TAKEN_OVER:
                say(str(e))
                return False
            say(f"not released ({type(e).__name__}: {e}); it runs out in {holding.TTL_S:.0f} s")
        finally:
            self.close()
        return True

    def wind_down(self) -> None:
        """Ask the idle park to wind the machine down now (`park --after 0`), and say what the hub answers: that it will, or `park.why_not`. A hub that
        does not answer leaves the machine holding where it is, for the idle park's own wait."""
        refused, park = None, None
        try:
            if self.client is None:
                self.client = api.Client(self.url, who=self.who)
            self.client.claim()
            if self.client.frame(fresh=True)["host"]["power"]["state"] == "off":
                say("the drives are off already: nothing to wind down")
                return
            try:
                self.client.command({"type": "park", "after": 0})
            except api.Refused as e:
                refused = str(e)
            park = self.client.frame(fresh=True)["host"].get("park")
        except Exception as e:  # noqa: BLE001 said, not swallowed: the hold has been let go
            say(
                f"not asked to wind the machine down ({type(e).__name__}: {e}); the machine holds where it is until the idle park takes it (its own wait, `park` in the frames)"
            )
            return
        finally:
            self.close()
        if why := (park or {}).get("why_not"):
            say(f"the machine is NOT wound down: {why}")
        elif refused:
            say(f"the machine is NOT wound down: {refused}")
        else:
            say(f"winding the machine down now (park: {park})")

    def close(self) -> None:
        if self.client is not None:
            self.client.close()
            self.client = None


def _in_our_session(p: psutil.Process) -> bool:
    try:
        return os.getsid(p.pid) == os.getsid(0)
    except OSError:  # it is gone, or the system tells nothing of another session's process
        return False


def _end_all(child: subprocess.Popen) -> None:
    """End the command and its descendants: a shell heeds a TERM only once its foreground program ends, and no one else ends that program here
    (jobdesk ends the whole tree only of a task it is told to kill). One that left for a session of its own is let be: it is made to outlive its
    caller, and the worker of tools/fw-flash.sh cut in its write leaves the board without firmware and the hub down (#954). What outlasts END_S is
    killed, and at once when this process is itself told to stop meanwhile."""
    try:
        root = psutil.Process(child.pid)
        tree = [p for p in (root, *root.children(recursive=True)) if _in_our_session(p)]
    except psutil.NoSuchProcess:
        tree = []
    for p in tree:
        with contextlib.suppress(psutil.NoSuchProcess):
            p.terminate()
    left = tree
    try:
        left = psutil.wait_procs(tree, timeout=END_S)[1]
    finally:
        for p in left:
            with contextlib.suppress(psutil.NoSuchProcess):
                p.kill()
    child.wait()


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
                return holding.REFUSED
            keeper.take(
                0
            )  # the command is still running: the bench again, unless another has it (then the hub refuses the command)


def _under_hold(keeper: Keeper, command: list[str], hold_id: str, minutes: float) -> int:
    """Run `command` under the hold just taken (none: say the id to export, for `minutes`), and end the hold with it, whatever ends it -> the exit status."""
    child, lost = None, False
    try:
        if command:
            child = subprocess.Popen(command)
        else:
            print(f"export {holding.ENV}={hold_id}", flush=True)
        return _keep(keeper, child, time.monotonic() + minutes * 60)
    except api.Refused as e:
        if e.code != holding.TAKEN_OVER:
            raise
        lost = True
        say(f"{e}{'' if child is None else '; the command is ended'}")
        if child is not None:
            _end_all(child)
        return holding.REFUSED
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
        default=holding.FULL,
        help="which verbs what runs under the hold may send: motion = the motion, observe and routine verbs (a refused verb is a result)",
    )
    ap.add_argument("--who", default=os.environ.get("SP2_WHO") or getpass.getuser())
    ap.add_argument("--hub", default="real", help="a hub's name in deploy/ops.json, or its URL")
    ap.add_argument("--for", dest="minutes", type=float, default=45.0, help="minutes an interactive hold lasts")
    ap.add_argument("--wait", type=float, default=10.0, help="minutes to wait for a bench somebody else has")
    ap.add_argument("command", nargs="*", help="run it as the holder (after --)")
    args = ap.parse_args(argv)
    hold_id = args.id or os.environ.get(holding.ENV) or uuid.uuid4().hex[:12]
    os.environ[holding.ENV] = hold_id  # (the client's URL names it, and so do the command's)

    def stop(signum, _frame):
        # once: a TERM to the task's whole tree (jobdesk kill, felix-run's cancel) reaches this process twice, since `uv run` passes its own
        # on; the second cut the release short and the hold ran out, a fault (#1171: 9 of 10 releases lost to a group TERM, 0 of 10 to one)
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        raise SystemExit(128 + signum)

    signal.signal(signal.SIGTERM, stop)
    why = args.why or " ".join(args.command)[:120] or "an interactive window"
    keeper = Keeper(args.hub if "://" in args.hub else paths.url(args.hub), why, args.who, args.scope)
    keeper.take(args.wait * 60)
    return _under_hold(keeper, args.command, hold_id, args.minutes)


if __name__ == "__main__":
    sys.exit(main())
