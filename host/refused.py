"""A request the crank-level rig will not carry out (P1.14b2): the message is the page's. A ValueError, as the command dispatch expects (host/realcmd.py
run: a ValueError is a refusal, said to the page)."""


class Refused(ValueError):
    """A request the bench will not carry out; the message is the page's."""
