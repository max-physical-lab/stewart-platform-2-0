"""Every number of the ball law, its filter, its judge of a held ball and its way planner: where it stands in the text (found by its name or by the words round it, so the table
follows the text), what it is, where it came from, what it is to do. python tune/table.py: the table; `patched`: the text of a file with some of them at other values."""
import ast, sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
B, K, E, P = "control/balancer.py", "control/kfkernel.py", "control/estimator.py", "control/pointplan.py"
# from where: `machine`: fixed by it or by a test's rule; `measured`; `derived`; `tuned`: by hand, by runs; `guessed`: written down once, no run says so; `numeric`: only how finely something is computed
# class: free (to be tuned or to go), fixed (not tuned), numeric


@dataclass(frozen=True)
class Number:
    id: str
    file: str
    at: str  # NAME, NAME[i], Class.field, or the text round it with the number between « and »
    unit: str
    origin: str
    does: str
    acts: str  # where it can act
    free: bool = True


N = [Number(*x) for x in (
    # the law
    ("e", B, "ControlSpec.e", "mm", "tuned 12-14", "error that costs as much as v mm/s or u of tilt: only e:v:u matter, so two of the three are free", "all"),
    ("v", B, "ControlSpec.v", "mm/s", "tuned 12-14", "see e", "all"),
    ("u", B, "ControlSpec.u", "mm/s²", "tuned 12-14", "see e (doubling e, v and u together changes nothing)", "all", False),
    ("level", B, "ControlSpec.level", "deg/s", "guessed", "how fast the plate goes level without a ball", "taken, end", False),
    ("plan", B, "ControlSpec.plan", "of the cap", "tuned 12-24", "acceleration a way asks of the ball", "G, H start"),
    ("plan_jerk", B, "ControlSpec.plan_jerk", "of the rate bound", "tuned (sweep, balance-limits.md)", "tilt rate a way asks", "G, H start"),
    ("plan_v", B, "ControlSpec.plan_v", "mm/s", "guessed", "speed limit of a way (200 mm at 0.5 of the cap reach about 700)", "G"),
    ("REST_DEG", B, "REST_DEG", "deg", "guessed", "plate counts as level", "end", False),
    ("ON_WAY_MM", B, "ON_WAY_MM", "mm", "guessed", "ball this near its way: the next way goes on from the way, else from the ball", "G, step"),
    ("BEHIND_0", B, "BEHIND_MM[0]", "mm", "tuned 12-25", "the way begins to wait; and the push begins", "G, held ball"),
    ("BEHIND_1", B, "BEHIND_MM[1]", "mm", "tuned 12-25", "the way stands; and the push is whole", "G, held ball"),
    ("NEAR_MM", B, "NEAR_MM", "mm", "test (10) less 0.5", "a lying ball this near its target is left there", "rest", False),
    ("STOP_MM", B, "STOP_MM", "mm", "tuned 12-25", "a rolling ball whose drag will stop it this near is left to it", "rest"),
    ("STOP_V", B, "STOP_V", "mm/s", "tuned 12-25", "and only below this speed", "rest"),
    ("PUSH", B, "PUSH", "mm/s³", "tuned 12-25", "how fast the push on a held ball grows", "held ball"),
    ("PAST_MM", B, "PAST_MM", "mm", "tuned 12-25", "how far past its target a pushed ball may go: limits the push", "held ball, hands"),
    ("BLIND_S", B, "BLIND_S", "s", "guessed", "lying ball not seen this long: no push", "gaps"),
    ("goes_v", B, "if speed > «1.0» else 1.0", "mm/s", "guard against 0/0", "a way slower than this does not wait", "G"),
    ("stays_drag", B, 'max(est["drag"], «1.0»)', "mm/s²", "guard against x/0", "least drag when the stopping way is worked out", "rest", False),
    ("bisect", B, "range(«12»)", "", "numeric", "steps of the search for the hardest push", "held ball", False),
    # the way planner
    ("THROW_JERK", P, "THROW_JERK", "mm/s³", "derived (0.7 of the rate bound)", "tilt rate of the test's own push", "H", False),
    ("LET_GO", P, "LET_GO", "of the speed", "tuned (main, 12-25)", "test's own push: let go of a ball this fast", "H", False),
    ("LET_GO_MM", P, "LET_GO_MM", "mm", "guessed", "and at the latest this far past", "H", False),
    ("EASY", P, "EASY", "× the speed", "tuned (main, 12-25)", "a ball up to so fast is not braked before the push", "H", False),
    ("HELD_MM", P, "HELD_MM", "mm", "guessed", "a ball that has not come so much farther", "H", False),
    ("HELD_S", P, "HELD_S", "s", "guessed", "for so long is held before the push", "H", False),
    ("HELD_JERK", P, "HELD_JERK", "mm/s³", "guessed", "and the plate then leans more, so fast", "H", False),
    ("run_twice", P, "self.duration = «2» * (", "×", "guessed", "a push that takes longer than so many times a free ball's is called off", "H", False),
    ("OUT_MM", P, "OUT_MM", "mm", "rail (120) less 5", "a way that goes farther out is not walked", "G", False),
    ("SPLITS", P, "SPLITS_DEG", "deg", "numeric", "splits of the bounds between the axes that are tried", "G", False),
    ("split_lo", P, "degrees(math.atan2(dy, dx)), «5.0»)", "deg", "numeric", "guard: no axis without a share", "G", False),
    # the filter's model
    ("meas_mm", E, "KFSpec.meas_mm", "mm", "guessed (camera measured: 0.014 to 0.046)", "least noise the filter takes a frame to have (× the learned one)", "all"),
    ("accel", E, "KFSpec.accel", "mm/s^1.5", "tuned", "unmodelled acceleration", "all"),
    ("uneven", E, "KFSpec.uneven", "mm/s²", "tuned (tennis: 180)", "pull of one place on the ball, σ", "all"),
    ("uneven_mm", E, "KFSpec.uneven_mm", "mm", "tuned", "way over which that pull changes", "all"),
    ("v0", E, "KFSpec.v0", "mm/s", "guessed", "speed of a ball just seen, σ", "start, hit"),
    ("level0", E, "KFSpec.level0", "mm/s²", "measured (REAL ≤ 2.1°)", "lean of the base, σ and most", "start", False),
    ("drag0", E, "KFSpec.drag0", "mm/s²", "measured (tennis: 122)", "drag of a ball nothing is known of", "start"),
    ("drag_sd", E, "KFSpec.drag_sd", "mm/s²", "guessed", "and its σ", "start"),
    ("gain_sd", E, "KFSpec.gain_sd", "", "guessed", "σ of how much more a ball feels a tilt", "unknown balls"),
    ("adapt", E, "KFSpec.adapt", "a frame", "guessed", "how fast the learned noise moves", "all"),
    ("adapt_scale", E, "KFSpec.adapt_scale", "×", "tuned", "noise the filter works with ÷ noise the frames show", "all"),
    ("HISTORY", E, "HISTORY", "s", "camera delay (0.025) with room", "how late a frame may come", "-", False),
    ("FRAMES", K, "FRAMES", "", "derived (CREEP_S at 200/s)", "frames kept", "-", False),
    ("SLOW", K, "SLOW", "mm/s", "tuned", "speed about which the drag turns round", "rest"),
    ("DRAG_MAX", K, "DRAG_MAX", "mm/s²", "guessed", "most drag believed", "unknown balls"),
    ("GAIN_MAX", K, "GAIN_MAX", "", "guessed", "most gain error believed", "unknown balls"),
    ("LEVEL_WALK", K, "LEVEL_WALK", "mm/s²/√s", "guessed", "how fast the level may drift", "long runs"),
    ("DRAG_WALK", K, "DRAG_WALK", "mm/s²/√s", "guessed", "how fast the drag may drift", "long runs"),
    # the filter's judge of frames
    ("NOISE_GAP", K, "NOISE_GAP", "s", "derived (4 frames)", "frames farther apart tell no noise", "75 fps, gaps", False),
    ("ODD_SD", K, "ODD_SD", "σ", "guessed", "a frame this far off did not see the ball", "hits, glints"),
    ("BESIDE", K, "BESIDE", "mm", "ball radius (20) less 5", "a frame no farther off may have seen it", "glints"),
    ("MISS_MIN", K, "MISS_MIN", "", "measured (camera's best)", "least share of the expected miss", "all"),
    ("odd_noise", K, "m[NOISE] *= «2»", "×", "guessed", "three odd frames that agree with nothing: more noise", "glints"),
    # the judge of a held ball
    ("STILL_S", K, "STILL_S", "s", "tuned 12-25", "a ball that shows no speed for so long lies", "held ball"),
    ("STILL_V", K, "STILL_V", "mm/s", "tuned 12-25", "no speed: less than this", "held ball"),
    ("still_sd", K, "STILL_V + «1.5» * on[4]", "σ", "guessed", "and this many σ of the frames' own", "held ball"),
    ("FAINT", K, "FAINT", "mm/s²", "tuned 12-25", "a ball with less drag is held by nothing", "low drag"),
    ("UNSURE_V", K, "UNSURE_V", "mm/s", "tuned 12-25", "the speed limit while the drag is not sure", "start, low drag"),
    ("unsure_n", K, "line(Z, n, t - «2» * STILL_S", "× STILL_S", "guessed", "and for so long", "start, low drag"),
    ("STOPS_V", K, "STOPS_V", "mm/s", "tuned 12-25", "a ball the filter has faster does not lie", "held ball"),
    ("SAYS", K, "SAYS", "× drag", "derived? (1/√3 for even odds)", "a ball that comes to lie: nothing pulls it, to within this", "held ball"),
    ("CREEP_SAYS", K, "CREEP_SAYS", "× drag", "guessed", "the same of a ball that creeps", "creeping ball"),
    ("SAYS_MIN", K, "SAYS_MIN", "mm/s²", "guessed", "and no surer than this", "low drag"),
    ("OFF_MM", K, "OFF_MM", "mm", "tuned 12-25", "a lying ball rolls once this far off its place", "held ball"),
    ("OFF_S", K, "OFF_S", "s", "tuned 12-25", "by the line through the frames of so long", "held ball"),
    ("off_sd", K, "max(OFF_MM, «4» * math.sqrt(", "σ", "guessed", "and at least this many σ off", "noisy camera"),
    ("off_line", K, "dx * dx + dy * dy > «0.49» * far * far", "far²", "guessed (0.7²)", "the line's end is this far off too", "held ball"),
    ("off_last", K, "far * far / «9»", "far²/", "guessed (1/3)", "and so was the frame before", "held ball"),
    ("off_v", K, "max(«15.0», 2 * on[4] * sig)", "mm/s", "guessed", "σ of the speed a loosened ball starts with", "held ball"),
    ("off_v_sd", K, "max(15.0, «2» * on[4] * sig)", "σ", "guessed", "and at least this many σ of the line's", "noisy camera"),
    ("roll_R", K, "«4» * R / on[5], sv", "× R/n", "derived (end of a line: 4/n)", "σ² of the place it starts from", "held ball", False),
    ("CREEP_S", K, "CREEP_S", "s", "tuned 12-25", "a lying ball creeps if the frames of so long", "creeping ball"),
    ("CREEP_V", K, "CREEP_V", "mm/s", "tuned 12-25", "show this speed", "creeping ball"),
    ("creep_sd", K, "CREEP_V + «3» * on[4]", "σ", "guessed", "and this many σ", "creeping ball"),
    ("creep_v", K, "_rolls(x, P, m, on, R, «5.0»)", "mm/s", "guessed", "σ of the speed it then starts with", "creeping ball"),
    ("lie_gain", K, "m[AT] += «0.05» * (z0;m[AT + 1] += «0.05» * (z1", "a frame", "guessed", "how fast the place of a lying ball follows the frames", "held ball"),
    ("PULL_SD", K, "PULL_SD", "σ", "tuned 12-25 (recordings: 1.94)", "a pull this far off the level is a hand", "hands"),
    ("elsewhere", K, "> «2» * s.uneven_mm", "× uneven_mm", "derived (95 % forgotten: 3)", "a ball that stops this far from where it last lay tells the level anew", "rest", True),
    ("line_n", K, "if c < «3» or", "frames", "derived (a line and its σ)", "least frames of a line", "gaps", False),
    ("line_half", K, "(t1 - t0) / «2»", "of the time", "guessed", "and the share of the time they reach over", "gaps", False),
)]
OF = {n.id: n for n in N}


def _spans(n: Number, text: str) -> list[tuple[int, int]]:
    """Where in `text` the number stands, from and to."""
    if "«" in n.at:
        out = []
        for part in n.at.split(";"):
            a, rest = part.split("«")
            num, b = rest.split("»")
            assert text.count(a + num + b) == 1, (n.id, text.count(a + num + b), a + num + b)
            i = text.index(a + num + b) + len(a)
            out.append((i, i + len(num)))
        return out
    lines = [0]
    for line in text.encode().split(b"\n"):
        lines.append(lines[-1] + len(line) + 1)
    raw = text.encode()
    pos = lambda l, c: len(raw[: lines[l - 1] + c].decode())
    cls, _, name = n.at.rpartition(".")
    name, _, i = name.partition("[")
    body = ast.parse(text).body
    if cls:
        body = next(x for x in body if isinstance(x, ast.ClassDef) and x.name == cls).body
    for x in body:
        for t in x.targets if isinstance(x, ast.Assign) else [x.target] if isinstance(x, ast.AnnAssign) else []:
            v = x.value
            if isinstance(t, ast.Tuple):
                names = [q.id for q in t.elts]
                if name not in names or not isinstance(v, ast.Tuple):
                    continue
                v = v.elts[names.index(name)]
            elif not (isinstance(t, ast.Name) and t.id == name):
                continue
            if i:
                v = v.elts[int(i[:-1])]
            return [(pos(v.lineno, v.col_offset), pos(v.end_lineno, v.end_col_offset))]
    raise KeyError(n.id)


def patched(file: str, text: str, to: dict[str, float]) -> str:
    """`text` of `file` with the numbers `to` {id: value}."""
    at = sorted(((s, id) for id in to if OF[id].file == file for s in _spans(OF[id], text)), reverse=True)
    for (a, b), id in at:
        text = text[:a] + repr(to[id]) + text[b:]
    return text


def values(root: Path = ROOT) -> dict[str, tuple]:
    """{id: (value, line)} as the text has them."""
    text = {f: (root / f).read_text() for f in (B, K, E, P)}
    out = {}
    for n in N:
        (a, b) = _spans(n, text[n.file])[0]
        out[n.id] = ast.literal_eval(text[n.file][a:b]), text[n.file].count("\n", 0, a) + 1
    return out


if __name__ == "__main__":
    now = values()
    print("| number | at | value | unit | from | what it is to do | acts in |\n|---|---|---|---|---|---|---|")
    for n in N:
        v, line = now[n.id]
        print(f"| {n.id}{'' if n.free else ' (fixed)'} | {n.file[8:]}:{line} | {v} | {n.unit} | {n.origin} | {n.does} | {n.acts} |")
    print(f"\n{len(N)} numbers, {sum(n.free for n in N)} free", file=sys.stderr)
