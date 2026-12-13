"""Who may write which keys of the calibration file: each actor's own top-level keys (ACTOR_KEYS, longest prefix wins), the keys a first
version may set, and the store's own. The judge of host/cal/calstore.py's writes (CalStore.update); split from it (stdlib only)."""

from __future__ import annotations

HOST_KEYS = ("legmap", "sign", "turns", "zero", "current_ma")
STORE_KEYS = ("rev", "write", "host_writes", "geom")  # (the store's own: an actor's change to `geom` is counted, see update)
_CREATED = {*HOST_KEYS, "meta", "version"}  # (what a first version of the file may set)
# actor prefix -> the top-level keys that actor may change (longest prefix wins; None = all but _DENY)
ACTOR_KEYS: dict[str, frozenset[str] | None] = {
    "host:save": frozenset({*HOST_KEYS, "meta", "version"}),  # a whole host calibration as a test seed (tests/calfixtures.py seed_cal)
    "host:rezero": frozenset({"turns", "zero", "pending", "last_abort", "trim_pending", "zeros"}),
    "host:reconcile": frozenset({"turns", "zero", "pending", "last_abort", "trim_pending", "zeros"}),  # (trim_pending: commit folds it, as rezero does)
    "host:zerocheck": frozenset({"zeros"}),  # the still that verifies a re-zero (host/calrun/zerocheck.py): its own key, no other
    "host:zeros": frozenset({"zeros"}),  # the trusted state the verified board calibration writes (host/calrun/zerocheck.py _mark): its own key
    "cal:migrate": frozenset({"zeros"}),  # the one-shot rewrite of the legacy marker (host/tools/zerosmigrate.py): its own key
    "host:trim": frozenset({"zero", "trim_pending"}),
    "host:current": frozenset({"current_ma"}),
    "bringup:": None,
    "calrun:validate": frozenset({"validate"}),  # the sim-vs-real gate (ident/validate.py): its own section, no host key
    "cal:restamp": frozenset({"geom"}),
    "cal:trim-discard": frozenset({"trim_pending"}),
    "cal:restore": None,
    "adopt": None,
    # the vision fit's writers, each for its own sections only
    "boardcal:lens": frozenset({"lens", "steps"}),
    "boardcal:selfcal": frozenset({"board", "steps"}),
    "skipwatch:baseline": frozenset({"board", "steps"}),
    "import:skip-baseline": frozenset({"lens", "board", "steps"}),
    "vision:tau": frozenset(
        {"latency", "camera"}
    ),  # the camera's latency τ (host/camera/visioncal.py measure_tau): the one `latency` section (method "vision"); `camera` only to drop the tau a store from before kept there
    "ident:geom": frozenset({"sense", "mech", "geomfit"}),  # the geometric identification (host/cal/geomfit.py, geomstore.py): its own sections
    "ident:lamp": frozenset({"latency"}),  # the camera's stamp lag, measured by switching the lamp (ident/camlatency.py lamp): its own section
    "ident:imu": frozenset({"imu"}),  # the plate IMU's identified mount, gains, biases and the base's level (host/cal/imucal.py): its own section
}
_DENY = {"bringup:": frozenset({"pending", "trim_pending"})}  # bring-up writes its own sections, host keys and meta only
PARTIAL_OK = (
    "bringup:",
    "cal:restore",
    "adopt",
    "boardcal:",
    "skipwatch:",
    "import:",
    "vision:",
    "ident:geom",
    "ident:imu",
    "ident:lamp",
)  # (a bring-up file lacks some of legmap/sign/turns/zero until its steps ran; the vision fits run before them too)


def rule(actor: str) -> tuple[str, frozenset[str] | None]:
    hits = [p for p in ACTOR_KEYS if actor.startswith(p)]
    if not hits:
        raise ValueError(f"unknown calibration actor {actor!r}: add it to host/cal/calrules.py ACTOR_KEYS")
    p = max(hits, key=len)
    return p, ACTOR_KEYS[p]


def changed_keys(before: dict, doc: dict) -> list[str]:
    """The top-level keys a write changes, the store's own excluded (STORE_KEYS[:3])."""
    return sorted({k for k in doc.keys() | before.keys() if doc.get(k) != before.get(k)} - set(STORE_KEYS[:3]))


def check_allowed(actor: str, prefix: str, allowed: frozenset[str] | None, keys: list[str], before: dict) -> None:
    """An actor may change only its own keys (its rule in `rule`); a first version of a file may set the host keys."""
    changed = set(keys) - (set() if before else _CREATED)
    bad = changed - allowed if allowed is not None else changed & _DENY.get(prefix, frozenset())
    if bad:
        raise ValueError(f"{actor} may not change {sorted(bad)}")
