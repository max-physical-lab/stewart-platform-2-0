"""How old the first frames after a port open are, on the real link: read off the daemon's raw logs (every byte, with its time).

    uv run --frozen python -B h3r/rawage.py LINKS_DIR

A connection starts at a log's first record or after 0.15 s without one. A STATUS carries the board's clock (`now`); its age when read is
(read time - now) less the least such difference of the next second. For each connection: the age and state of the first STATUS the
handshake can have judged (read after the open's drain, before the answer to the connect probe), and the first one after that answer."""

import gzip
import json
import os
import statistics as st
import struct
import sys
from pathlib import Path

sys.path.insert(0, os.getcwd())

from host.link import wire  # noqa: E402

HEAD = struct.Struct("<dBI")
GAP, LOOK = 0.15, 1.0
SINCE = "20261219-232500"  # c334a45b5: the first STATUS is taken before the probe (by commit time; a hub of that image starts later)


def records(seg, most=None):
    try:
        with gzip.open(seg) if seg.suffix == ".gz" else open(seg, "rb") as f:
            data = f.read() if most is None else f.read(most)
    except (OSError, EOFError):
        return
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
    ans = None if probe is None else next((i for i, (t, m) in enumerate(up) if isinstance(m, wire.MpwrState) and m.seq == probe[1].seq), None)
    if probe is not None and ans is None:
        return None
    offs = [t - m.status.now for t, m in stat]
    base = min(offs[len(offs) // 4 :])
    t_open = recs[0][0]
    # the drain's bytes carry the time of the open; the handshake decodes the reads after them
    before = [(t, m) for t, m in up[:ans] if isinstance(m, wire.StatusMsg)]
    held = [x for x in before if x[0] == t_open]
    seen = [x for x in before if x[0] > t_open]
    after = None if ans is None else next(((t, m) for t, m in up[ans:] if isinstance(m, wire.StatusMsg)), None)
    others = [type(m).__name__ for t, m in up[:ans] if t > t_open and not isinstance(m, wire.StatusMsg)]

    def row(x):
        return None if x is None else [round((x[0] - x[1].status.now - base) * 1e3, 2), x[1].status.state, x[1].seq, f"{x[1].cfg:08x}"]

    stops = [t for t, m in down if isinstance(m, wire.PowerCmd) and m.action == "stop" and t < (after[0] if after else 0) + 0.6]
    return {
        "gap_s": None if gap is None else round(gap, 3),
        "probe": probe is not None,
        "held": len(held),
        "held_oldest": row(held[0]) if held else None,
        "first": row(seen[0]) if seen else None,
        "seen": len(seen),
        "after": row(after),
        "others": others[:6],
        "stop": bool(stops),
        "refused": [m.text for t, m in up if isinstance(m, wire.Reply) and not m.ok][:2],
    }


ORDER = {"sessions": 0, "status": 0, "status_same_seq": 0, "status_seq_back": 0, "now_back": 0, "replies": 0, "reply_seq_twice": 0, "undecodable": 0}


def order(recs):
    """Swapped or repeated frames on the real link: STATUS by its own number and clock, replies by the number they carry."""
    last, seen = None, set()
    ORDER["sessions"] += 1
    for i, (t, m) in enumerate(frames(recs, 1)):
        if m is None:
            ORDER["undecodable"] += i > 0
        elif isinstance(m, wire.StatusMsg):
            ORDER["status"] += 1
            if last is not None:
                step = (m.seq - last.seq) & 0xFFFF
                ORDER["status_same_seq"] += step == 0
                ORDER["status_seq_back"] += step > 0x8000
                ORDER["now_back"] += m.status.now < last.status.now
            last = m
        elif isinstance(m, (wire.Reply, wire.MpwrState)):
            ORDER["replies"] += 1
            ORDER["reply_seq_twice"] += m.seq in seen
            seen.add(m.seq)


def main():
    out, folders = [], [Path(x) for x in sys.argv[1:]]
    names = sorted({p.name.split(".raw.")[0] for f in folders for p in f.glob("*.jsonl.raw.*")})
    for name in sorted(names, reverse=True):
        segs = {}
        for f in folders:
            for p in f.glob(name + ".raw.*"):
                k = p.name.split(".raw.")[1].split(".")[0]
                if k.isdigit():  # (the rest are other files about the log)
                    segs.setdefault(int(k), p)
        text = next((f / name).read_text() for f in folders if (f / name).exists()) if any((f / name).exists() for f in folders) else ""
        ups = sum('"kind": "rt_link_state"' in x and '"up": true' in x or '"kind": "reconnected"' in x or '"kind": "up"' in x for x in text.splitlines())
        whole = ups > 1 and name[5:20] >= SINCE  # (a reconnect inside the session: all of it is read; else its first second)
        last, cur, gap, t0 = None, None, None, None

        def end():
            if cur:
                r = judge(cur, gap)
                if r is not None:
                    out.append({"log": name[5:20], "t": round(t0, 2), "whole": whole, **r})
                    print(json.dumps(out[-1]), flush=True)

        for k in sorted(segs) if whole else [k for k in (0,) if k in segs]:
            for t, d, b in records(segs[k], None if whole else 3_000_000):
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
        order(records(segs[0], 1_000_000) if 0 in segs else ())
    print("# order of the frames as read, first 1 MB of each session:", json.dumps(ORDER), flush=True)
    since = SINCE
    for name, rows in (
        ("opens with a probe, sessions since 12-19 23:25", [r for r in out if r["probe"] and r["log"] >= since]),
        ("opens with a probe, before", [r for r in out if r["probe"] and r["log"] < since]),
        ("opens without a probe (the Python link)", [r for r in out if not r["probe"]]),
    ):
        for where, part in (("a new session", [r for r in rows if r["gap_s"] is None]), ("a reconnect", [r for r in rows if r["gap_s"] is not None])):
            if not part:
                continue
            print(f"# {name}; {where}: {len(part)}; with bytes held by the port at the open: {sum(r['held'] > 0 for r in part)}")
            for what in ("held_oldest", "first", "after"):
                x = sorted(r[what][0] for r in part if r[what])
                if x:
                    print(f"#   age ms, {what}: n {len(x)} median {st.median(x)} p90 {x[int(len(x) * 0.9)]} max {x[-1]}; over 50 ms: {sum(v > 50 for v in x)}; over 1 s: {sum(v > 1000 for v in x)}")
            dif = [r for r in part if r["first"] and r["after"] and (r["first"][1] != r["after"][1] or r["first"][3] != r["after"][3])]
            print(f"#   the first one's state or config differs from the one after the answer: {len(dif)} {[(r['log'], r['t'], r['gap_s'], r['first'], r['after'], r['stop'], r['refused']) for r in dif][:12]}")
            print(f"#   states of the first: { {s: sum(1 for r in part if r['first'] and r['first'][1] == s) for s in {r['first'][1] for r in part if r['first']}} }")


if __name__ == "__main__":
    main()
