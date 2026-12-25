"""How old the first frames after a port open are, on the real link: read off the daemon's raw logs (every byte, with its time).

    uv run --frozen python -B h3r/rawage.py LINKS_DIR

A connection starts at a log's first record or after 0.15 s without one. A STATUS carries the board's clock (`now`); its age when read is
(read time - now) less the least such difference of the next second. For each connection: the age and state of the first STATUS the
handshake can have judged (read after the open's drain, before the answer to the connect probe), and the first one after that answer."""

import gzip
import json
import statistics as st
import struct
import sys
from pathlib import Path

from host.link import wire

HEAD = struct.Struct("<dBI")
GAP, LOOK = 0.15, 1.0


def records(seg):
    data = seg.read_bytes()
    if seg.suffix == ".gz":
        data = gzip.decompress(data)
    at = 0
    while at + HEAD.size <= len(data):
        t, d, n = HEAD.unpack_from(data, at)
        at += HEAD.size
        if at + n > len(data):
            return
        yield t, d, data[at : at + n]
        at += n


def frames(recs, direction):
    buf = b""
    for t, d, b in recs:
        if d != direction:
            continue
        *whole, buf = (buf + b).split(b"\0")
        for raw in whole:
            try:
                yield t, wire.decode(raw) if raw else None
            except wire.WireError:
                yield t, None


def judge(recs, gap):
    up = [(t, m) for t, m in frames(recs, 1) if m is not None]
    down = [(t, m) for t, m in frames(recs, 0) if m is not None]
    stat = [(t, m) for t, m in up if isinstance(m, wire.StatusMsg)]
    if len(stat) < 20:
        return None
    probe = next(((t, m) for t, m in down if isinstance(m, wire.MpwrCmd) and m.level == wire.MPWR_QUERY), None)
    if probe is None:
        return None
    ans = next((i for i, (t, m) in enumerate(up) if isinstance(m, wire.MpwrState) and m.seq == probe[1].seq), None)
    if ans is None:
        return None
    offs = [t - m.status.now for t, m in stat]
    base = min(offs[len(offs) // 4 :])
    t_open = recs[0][0]
    # the drain's bytes carry the time of the open; the handshake decodes the reads after them
    before = [(t, m) for t, m in up[:ans] if isinstance(m, wire.StatusMsg)]
    held = [x for x in before if x[0] == t_open]
    seen = [x for x in before if x[0] > t_open]
    after = next(((t, m) for t, m in up[ans:] if isinstance(m, wire.StatusMsg)), None)
    others = [type(m).__name__ for t, m in up[:ans] if t > t_open and not isinstance(m, wire.StatusMsg)]

    def row(x):
        return None if x is None else [round((x[0] - x[1].status.now - base) * 1e3, 2), x[1].status.state, x[1].seq, f"{x[1].cfg:08x}"]

    stops = [t for t, m in down if isinstance(m, wire.PowerCmd) and m.action == "stop" and t < (after[0] if after else 0) + 0.6]
    return {
        "gap_s": None if gap is None else round(gap, 3),
        "probe_after_first_ms": round((probe[0] - t_open) * 1e3, 2),
        "held": len(held),
        "held_oldest": row(held[0]) if held else None,
        "first": row(seen[0]) if seen else None,
        "seen": len(seen),
        "after": row(after),
        "others": others[:6],
        "stop": bool(stops),
        "refused": [m.text for t, m in up if isinstance(m, wire.Reply) and not m.ok][:2],
    }


def main():
    out, folder = [], Path(sys.argv[1])
    for log in sorted(folder.glob("*.jsonl")):
        segs = sorted((p for p in folder.glob(log.name + ".raw.*")), key=lambda p: int(p.name.split(".raw.")[1].split(".")[0]))
        if not segs:
            continue
        last, cur, gap, t0 = None, None, None, None
        n = 0

        def end():
            nonlocal n
            if cur:
                r = judge(cur, gap)
                if r is not None:
                    n += 1
                    out.append({"log": log.stem[-15:], "t": round(t0, 2), **r})

        for seg in segs:
            for t, d, b in records(seg):
                if last is None or t - last > GAP:
                    end()
                    gap, cur, t0 = None if last is None else t - last, [], t
                last = t
                if cur is not None:
                    if t - t0 <= LOOK:
                        cur.append((t, d, b))
                    else:
                        end()
                        cur = None
        end()
    for r in out:
        print(json.dumps(r))
    for name, rows in (("a new session's open", [r for r in out if r["gap_s"] is None]), ("a reconnect in a session", [r for r in out if r["gap_s"] is not None])):
        a = sorted(r["first"][0] for r in rows if r["first"])
        b = sorted(r["after"][0] for r in rows if r["after"])
        dif = [r for r in rows if r["first"] and r["after"] and r["first"][1] != r["after"][1]]
        print(f"# {name}: {len(rows)} connections; none before the answer: {sum(r['first'] is None for r in rows)}")
        for what, x in (("first STATUS judged", a), ("first STATUS after the probe's answer", b)):
            if x:
                print(f"#   age ms, {what}: n {len(x)} min {x[0]} median {st.median(x)} p90 {x[int(len(x) * 0.9)]} max {x[-1]}; over 50 ms: {sum(v > 50 for v in x)}")
        print(f"#   its state differs from the one after the answer: {len(dif)} {[(r['log'], r['t'], r['first'], r['after']) for r in dif][:12]}")


main()
