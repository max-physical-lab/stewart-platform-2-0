"""Every command kind host/commands.py dispatches is one host/policy.py admits: a kind missing from
policy.KINDS is refused as unknown before it reaches the inbox (Return's aim was, at d96e5c7)."""
from host.verbs import message_types

KINDS = message_types()


def dispatched() -> set[str]:
    """The message types the sim's handler table serves (host/commands.py SIM_HANDLERS: keyed by verb row or by type)."""
    from host.commands import SIM_HANDLERS
    return {name.split(".", 1)[0] for name in SIM_HANDLERS}


def test_every_dispatched_kind_is_admitted():
    kinds = dispatched()
    assert kinds, "found no handlers in host/commands.py SIM_HANDLERS"
    assert kinds <= KINDS, f"commands.py handles kinds gate.py refuses: {sorted(kinds - KINDS)}"
