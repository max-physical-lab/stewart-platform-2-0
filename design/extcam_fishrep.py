"""The report of design/extcam_fish.py: candidate table, elevation sweeps, ranks against ext3_best."""

from __future__ import annotations

from balance.extfish import FISHEYES

RETURNS = ("drop 0.5", "lob 1", "toss 1.5", "throw 2", "flat 2", "throw 3")  # returning/reach.py INCOMING's order (m)
SLACK = 15 - 1e-6  # deg from a leg mount


def family(r: dict) -> str:
    lay = r["layout"]
    az = lay["az"]
    if lay["lens"] in FISHEYES:
        return "fish one-out" if az is not None else "fish all3"
    if az is None:
        return "pinhole ring"
    return "pinhole 4 cams" if len(az) == 4 else "pinhole 2in+1out"


def line(what: str, r: dict) -> str:
    x = r["extras"]
    s3, s10, px, b = x["sigma"]["300"], x["sigma"]["1000"], x["px"], x["blind"]
    eps = min((v for v in b["elev_low"] if v == v), default=float("nan"))
    return (f"| {what} | {r['label']} | {r['J']:.3f} | {r['J_eq']:.3f} | {r['L']:.2f} | {r['F100']:.2f} | {r['near']:.2f} | {r['tilt']:.2f} | "
            f"{r['touch_mm']:.0f} | " + " | ".join(str(v) for v in r["leads_ms"][6:12]) +
            f" | {s3['sx']:.2f}/{s3['sz']:.2f} | {s10['sx']:.2f}/{s10['sz']:.2f} | "
            f"{px['1280x960@120']['1m']:.0f}/{px['1280x960@120']['3m']:.0f} | {px['320x240@480']['1m']:.1f}/{px['320x240@480']['3m']:.1f} | "
            f"{b['h_two']:.0f} | {eps:.0f} | {r['usb_buses']} |")


HEAD = ("| what | layout | J | J_eq | L | F100 | near | tilt | touch σ | " + " | ".join(RETURNS) + " | σ300 xy/z | σ1000 xy/z | px 1m/3m @1280 | px 1m/3m @320 | "
        "blind h (≥ 2 cams) mm | lowest elev ° | USB |")


def report(base: list[dict], rows: list[dict]) -> str:
    ok = [r for r in rows if r["post_deg"] >= SLACK]
    ref = base[0]
    md = ["Return throws' lead in ms; σ in mm rms (rays, ≥ 2 cameras); px = the golf ball's diameter on the axis at 1 and 3 m; blind h = lowest "
          "ball-center height over the plate top at which ≥ 2 cameras see the axis; lowest elev = of the lowest-seeing camera, toward the center.", "",
          HEAD, "|" + "---|" * (HEAD.count("|") - 1)]
    md += [line("ext3_best", ref), line("ext3_listed", base[1]), line("preset ext3", base[2])]
    for key in ("J_eq", "J"):
        for r in sorted(ok, key=lambda r: -r[key])[:6]:
            md.append(line(f"top by {key}", r))
    for fam in sorted({family(r) for r in ok} - {"fish all3", "fish one-out"}):
        r = max((r for r in ok if family(r) == fam), key=lambda r: r["J_eq"])
        md.append(line(f"best {fam} (J_eq)", r))
    md += ["", "Elevation sweeps (best of rolls and azimuths; J / J_eq / near):", "", "| lens | family | mode | " + " | ".join(f"{e:g}°" for e in sorted({r['layout']['elev'][0] for r in ok if family(r).startswith('fish')})) + " |", ""]
    els = sorted({r["layout"]["elev"][0] for r in ok if family(r).startswith("fish")})
    md[-1] = "|" + "---|" * (3 + len(els))
    for lens in ("fish160", "fish180", "fish200"):
        for fam in ("fish all3", "fish one-out"):
            for mode in ("320x240@480", "1280x960@120"):
                sel = [r for r in ok if r["layout"]["lens"] == lens and family(r) == fam and r["layout"]["mode"] == mode]
                if not sel:
                    continue
                cells = []
                for e in els:
                    q = [r for r in sel if r["layout"]["elev"][0] == e]
                    b = max(q, key=lambda r: r["J_eq"]) if q else None
                    cells.append(f"{b['J']:.3f} / {b['J_eq']:.3f} / {b['near']:.2f}" if b else "-")
                md.append(f"| {lens} | {fam} | {mode} | " + " | ".join(cells) + " |")
    allr = ok + [ref]
    for key in ("J", "J_eq"):
        rank = sorted(allr, key=lambda r: -r[key])
        beat = [r for r in rank if r[key] > ref[key]]
        md.append("")
        md.append(f"ext3_best ranks {len(beat) + 1} of {len(allr)} by {key} ({ref[key]:.3f}); {len(beat)} candidates beat it: "
                  + ", ".join(sorted({family(r) for r in beat})))
    return "\n".join(md)


def detail(rows: list[dict]) -> str:
    """The user's sweep: 160° and 180° equidistant, elevation 80–120°, all three or one outward + two zenith, per mode: the best of the
    rolls and azimuths by J_eq, with everything the question asked for."""
    ok = [r for r in rows if r["post_deg"] >= SLACK and family(r).startswith("fish")]
    md = [HEAD.replace("| what |", "| lens / family / mode |"), "|" + "---|" * (HEAD.count("|") - 1)]
    for lens in ("fish160", "fish180"):
        for fam in ("fish all3", "fish one-out"):
            for mode in ("1280x960@120", "320x240@480"):
                for e in (80.0, 90.0, 95.0, 100.0, 105.0, 110.0, 120.0):
                    q = [r for r in ok if r["layout"]["lens"] == lens and family(r) == fam and r["layout"]["mode"] == mode and r["layout"]["elev"][0] == e]
                    if q:
                        md.append(line(f"{lens} {fam.split()[1]} {mode.split('@')[0]} {e:g}°", max(q, key=lambda r: r["J_eq"])))
    return "\n".join(md)
