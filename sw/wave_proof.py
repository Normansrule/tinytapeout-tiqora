"""wave_proof.py — a proof of the wave meter (tpctl.wave_from_events) for every
timestamp, by symbolic execution of the real function.

The wave meter turns captured edges into periods, high time and duty. This
script runs the function itself (imported from sw/tpctl.py, not a copy) on
events whose timestamps are z3 integers (any 27-bit value), follows every path
its comparisons can take, and asks z3 whether any timestamps make its answer
differ from an independent reference written from the docstring:

  * only hardware events on the asked pin count; marks and other pins are skipped
  * reading stops once `periods` full periods (rise to rise) are in
  * two edges in a row the same way on that pin, before then, raise LostEdge
  * fewer periods than asked raise ValueError
  * period i = rise[i+1] - rise[i], high i = fall between them - rise[i],
    both modulo 2^27 (the timestamp wraps), and min / max over the periods

Every sequence of up to MAX_EVENTS events is tried (rising and falling edges on
the pin, a software mark, an edge on another pin), with periods 1 to 3; the
timestamps are unbounded within 27 bits, so the wrap is covered. The bound is
on the number of events, not on time.

Usage, from the repository root:
    python3 sw/wave_proof.py            the proof
    python3 sw/wave_proof.py --mutants  break the meter six ways; each must fail
Needs z3 (pip install z3-solver).
"""
import importlib.util, itertools, os, sys, types

import z3

HERE = os.path.dirname(os.path.abspath(__file__))
MAX_EVENTS = int(os.environ.get("WAVE_PROOF_EVENTS", "8"))
MOD = 1 << 27
PIN = 2                       # the pin measured; OTHER is any other pin
OTHER = 5
KINDS = [  # (software, channel, rising)
    (False, PIN, True), (False, PIN, False), (True, PIN, True), (False, OTHER, False)]


def load_tpctl(source=None):
    """tpctl as a module: the file on disk, or (for a mutant) edited source."""
    path = os.path.join(HERE, "tpctl.py")
    if source is None:
        spec = importlib.util.spec_from_file_location("tpctl_under_proof", path)
        mod = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = mod                  # dataclasses look the module up
        spec.loader.exec_module(mod)
        return mod
    mod = types.ModuleType("tpctl_mutant")
    mod.__file__ = path
    sys.modules[mod.__name__] = mod
    exec(compile(source, path, "exec"), mod.__dict__)
    return mod


# ---------------------------------------------------------------------
# Symbolic integers that the unmodified function can compute with
# ---------------------------------------------------------------------
class Path:
    """Decides each comparison the function makes, one path at a time."""
    def __init__(self, forced):
        self.forced, self.taken, self.cond = list(forced), [], []

    def decide(self, b):
        i = len(self.taken)
        v = self.forced[i] if i < len(self.forced) else False
        self.taken.append(v)
        self.cond.append(b if v else z3.Not(b))
        return v


PATH = None


def lift(x):
    return x.e if isinstance(x, Sym) else z3.IntVal(x)


class SymBool:
    def __init__(self, b):
        self.b = b

    def __bool__(self):
        return PATH.decide(self.b)


class Sym:
    def __init__(self, e):
        self.e = e

    def __add__(self, o):  return Sym(self.e + lift(o))
    def __radd__(self, o): return Sym(lift(o) + self.e)
    def __sub__(self, o):  return Sym(self.e - lift(o))
    def __rsub__(self, o): return Sym(lift(o) - self.e)

    def __and__(self, o):
        # x & (2^k - 1) on a Python int is x mod 2^k, negatives included
        assert isinstance(o, int) and (o + 1) & o == 0, "only a low-bits mask is modelled"
        return Sym(self.e % (o + 1))
    __rand__ = __and__

    def __lt__(self, o): return SymBool(self.e < lift(o))
    def __le__(self, o): return SymBool(self.e <= lift(o))
    def __gt__(self, o): return SymBool(self.e > lift(o))
    def __ge__(self, o): return SymBool(self.e >= lift(o))
    def __hash__(self):  return id(self)


# ---------------------------------------------------------------------
# The reference, from the docstring alone
# ---------------------------------------------------------------------
def reference(kinds, ts, periods):
    """("ok", (periods, period_sum, high_sum, min, max)) or ("LostEdge"/"ValueError", None)."""
    pin = [(r, t) for (sw, ch, r), t in zip(kinds, ts) if not sw and ch == PIN]
    taken = []
    for r, t in pin:                                   # stop once enough periods are in
        if max(0, sum(1 for x, _ in taken if x) - 1) >= periods:
            break
        taken.append((r, t))
    for a, b in zip(taken, taken[1:]):
        if a[0] == b[0]:
            return "LostEdge", None
    rises = [i for i, (r, _) in enumerate(taken) if r]
    if len(rises) - 1 < periods:
        return "ValueError", None
    per, high = [], []
    for i, j in zip(rises, rises[1:]):
        per.append((taken[j][1] - taken[i][1]) % MOD)
        high.append((taken[j - 1][1] - taken[i][1]) % MOD)   # alternation: j - 1 is the fall
    lo = hi = per[0]
    for p in per[1:]:
        lo, hi = z3.If(p < lo, p, lo), z3.If(p > hi, p, hi)
    return "ok", (len(per), z3.Sum(per), z3.Sum(high), lo, hi)


# ---------------------------------------------------------------------
# The proof
# ---------------------------------------------------------------------
def run_all_paths(tp, kinds, ts, periods):
    """Every path of the real function on these events: (path condition, outcome)."""
    global PATH
    events = [tp.Event(sw, ch, r, Sym(t)) for (sw, ch, r), t in zip(kinds, ts)]
    todo, out = [[]], []
    while todo:
        PATH = Path(todo.pop())
        try:
            w = tp.wave_from_events(events, PIN, periods)
            res = ("ok", tuple(lift(v) for v in (w.periods, w.period_sum, w.high_sum,
                                                  w.period_min, w.period_max)))
        except tp.LostEdge:
            res = ("LostEdge", None)
        except ValueError:
            res = ("ValueError", None)
        out.append((z3.And(PATH.cond) if PATH.cond else z3.BoolVal(True), res))
        for i in range(len(PATH.forced), len(PATH.taken)):     # the branches not yet taken
            todo.append(PATH.taken[:i] + [True])
    return out


def prove(tp, max_events=MAX_EVENTS, stop_at_first=False):
    """Number of (sequence, periods) cases and the first failure, or None."""
    s = z3.Solver()
    cases = 0
    for n in range(0, max_events + 1):
        ts = [z3.Int(f"t{i}") for i in range(n)]
        bounds = [z3.And(t >= 0, t < MOD) for t in ts]
        for kinds in itertools.product(KINDS, repeat=n):
            for periods in (1, 2, 3):
                cases += 1
                ref = reference(kinds, ts, periods)
                for cond, res in run_all_paths(tp, kinds, ts, periods):
                    s.push()
                    s.add(*bounds, cond)
                    if res[0] != ref[0]:
                        bad = s.check() == z3.sat           # a real path with the wrong outcome
                    elif res[0] == "ok":
                        s.add(z3.Or([a != b for a, b in zip(res[1], ref[1])]))
                        bad = s.check() == z3.sat
                    else:
                        bad = False
                    model = s.model() if bad else None
                    s.pop()
                    if bad:
                        return cases, (kinds, periods, res[0], ref[0], model)
    return cases, None


MUTANTS = [
    ("wave: the 27-bit wrap is not undone", "return (later - earlier) & TS_MASK", "return (later - earlier)"),
    ("wave: high time measured from the fall to the next rise",
     "w.high_sum += ts_diff(last_fall, last_rise)", "w.high_sum += ts_diff(ev.timestamp, last_fall)"),
    ("wave: min keeps the longest period", "w.period_min = min(w.period_min, p)", "w.period_min = max(w.period_min, p)"),
    ("wave: lost edges go unnoticed", "if ev.rising == prev:", "if False:"),
    ("wave: software marks count as edges", "if ev.software or ev.channel != channel:", "if ev.channel != channel:"),
    ("wave: reads one period too many", "if w.periods >= periods:", "if w.periods > periods:"),
]


def main():
    if "--mutants" in sys.argv:
        src = open(os.path.join(HERE, "tpctl.py")).read()
        caught = 0
        for name, a, b in MUTANTS:
            if src.count(a) != 1:
                print(f"  PATTERN NOT FOUND  {name}")
                continue
            _, fail = prove(load_tpctl(src.replace(a, b)), max_events=min(MAX_EVENTS, 5))
            if fail:
                caught += 1
                print(f"  caught  {name}: {fail[2]} where the reference gives {fail[3]}")
            else:
                print(f"  MISSED  {name}")
        print(f"wave meter mutants: {caught} of {len(MUTANTS)} caught")
        print(f"{len(MUTANTS)} checks, {len(MUTANTS) - caught} failures")
        sys.exit(0 if caught == len(MUTANTS) else 1)
    cases, fail = prove(load_tpctl())
    if fail:
        kinds, periods, got, want, model = fail
        print(f"FAIL  wave meter: {got}, reference {want}, periods={periods}, events={kinds}, {model}")
        sys.exit(1)
    print(f"  ok    wave meter: proven for every 27-bit timestamp, "
          f"{cases} event sequences of up to {MAX_EVENTS} events x periods 1-3")
    print("1 checks, 0 failures")


if __name__ == "__main__":
    main()
