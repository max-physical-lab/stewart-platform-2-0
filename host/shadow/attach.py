"""Whether a served session has a shadow, and its wiring (docs/unify-plan/05 P2.4c; D-3's carrier): with SP2_SHADOW=1 a ShadowFeed,
the session's `shadow` and a companion (started and stopped with the session's threads). Without it, `live.shadow` is None: the
frame and the hello say so, and the `shadow` verb is refused."""

from __future__ import annotations

from . import feed


def attach(live, kind: str, rig_kind: str) -> feed.ShadowFeed | None:
    live.shadow = None
    if not feed.enabled(kind, rig_kind):
        return None
    f = feed.ShadowFeed(live)
    live.shadow = f
    live.companions.append(f)
    return f
