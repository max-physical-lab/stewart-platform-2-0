"""Existing full-simulator runs, by level: python lab/readsteps.py RUN FILE ..."""
import collections, json, subprocess, sys
import numpy as np
for run, f in zip(sys.argv[1::2], sys.argv[2::2]):
    d = [json.loads(l) for l in subprocess.run(["git", "show", f"origin/review/run-{run}:run-out/{f}"], capture_output=True, text=True).stdout.splitlines() if l.startswith("{")]
    by = collections.defaultdict(list)
    for v in d:
        by[("rand" if str(v["truth"]).startswith("rand") else v["truth"].split(":")[0], v["test"])].append(v)
    print("==", run, len(d))
    for k, x in by.items():
        e = [q for v in x for q in v.get("steps", {}).get("each", [])]
        line = f"{k[0]:7}{k[1]:4} ok {sum(v['ok'] for v in x)}/{sum(v['void'] is None for v in x)} rail {sum(bool((v.get('rail') or {}).get('contacts')) for v in x)}"
        if e:
            s = np.array([np.nan if q["settle_s"] is None else q["settle_s"] for q in e]); r = np.array([np.nan if q["reach_s"] is None else q["reach_s"] for q in e])
            line += f" | points {len(e)} d {np.median([q['d_mm'] for q in e]):.0f} mm: in 10 mm once {np.mean(~np.isnan(r)):.0%} after {np.nanmedian(r):.2f} s; kept {np.mean(~np.isnan(s)):.0%} after {np.nanmedian(s):.2f} s; at the end off {np.median([q['final_mm'] for q in e if q['final_mm'] is not None]):.0f} mm; past {np.median([q['overshoot_mm'] for q in e]):.0f} mm"
        p = [v["path"] for v in x if v.get("path") and v["path"]["rms_mm"] is not None]
        if p:
            line += f" | rms {np.median([q['rms_mm'] for q in p]):.1f} worst {max(q['rms_mm'] for q in p):.1f}, most {np.median([q['max_mm'] for q in p]):.0f}/{max(q['max_mm'] for q in p):.0f}, behind {np.median([q['lag_ms'] or 0 for q in p]):.0f} ms"
        print(line)
