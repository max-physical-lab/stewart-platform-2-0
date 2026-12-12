"""Why a motion ended short, said from what the frames and its score show (host/client/api.py arrival): the late reads, the late tick."""


def behind(h: dict) -> str | None:
    """The host block's own word on a tick that ran late (`tick`: host/served/realrun.py jitter, counted since the hub started); None: none did."""
    t = h.get("tick") or {}
    if not (t.get("overruns") or t.get("skipped")):
        return None
    return (
        f"no fault, loss, cancel or limit, but the host's tick has run late: {t.get('overruns', 0)} overruns and {t.get('skipped', 0)} skipped ticks since the "
        f"hub started, worst {t.get('max_ms', 0.0):.0f} ms late over its last ticks (the host behind real time drops late targets: `fw log`)"
    )


def late_reads(score: dict) -> str | None:
    """Why a motion ended short when the reads say it: most of its samples had a read older than the firmware's limit (the host behind real time)."""
    r = score.get("read") or {}
    if not r.get("stale_share", 0) > 0.5:
        return None
    return f"the encoders' reads were older than {r['limit_ms']:g} ms for {r['stale_share']:.0%} of it (up to {(r.get('age_ms') or {}).get('max')} ms): the host was behind real time"
