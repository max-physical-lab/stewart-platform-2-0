"""The contract the clients and the server share: the verb table (generated from verbs.py) and the mode registry."""

from host.contract import (
    verbtable as _verbtable,
)  # registers VERBS with verbs.rows() (verbtable.py); verbs cannot import it back

__all__ = ["_verbtable"]
