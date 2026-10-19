"""Is a pose inside the machine's motion space as it is (host/disturb.py's responses): without the
operational error ball (twin/space.py Space's engine: where the machine is, not where a command may
go) — it closes, every joint and partner range holds, and no two parts come closer than the space's
margin (the meshes). ~10–25 ms a check (130 ms the first, compiling), so a live session asks its
certify worker (host/certify.py `Walks.inside`), never its own thread."""

from __future__ import annotations


def nominal(space, pose) -> bool:
    """`pose` inside the motion space, from zero (the branch the machine is on, not the last check's)."""
    from space.kinematic import kinematic  # noqa: PLC0415 — the engine's process only
    sp = space.srv.space
    with space.srv.lock:
        P = space._platform()
        P.reset()
        k = kinematic(P, [float(x) for x in pose], sp.limits, sp.partners, None)
        if k["stop"] is not None:
            return False
        rep = sp.collider.check(sp.collider.placement.pose_state(k["r"]), margin=sp.margin)
        return not rep["collisions"] and not rep["near"]
