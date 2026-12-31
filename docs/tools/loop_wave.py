#!/usr/bin/env python3
"""loop_wave.py — draw docs/images/loop_wave.svg: the board qualification
(`tpctl.py qualify --loopback`) at the pins, from a real simulation.

    python3 docs/tools/loop_wave.py --extract test/loop_raw.txt OUT
                                             decode the bench's raw pin log
    python3 docs/tools/loop_wave.py           write the SVG
    python3 docs/tools/loop_wave.py --check   exit 1 if the SVG is stale
    python3 docs/tools/loop_wave.py --mutants show the check catches broken copies

The cocotb test test_board_qualify_loopback runs tpctl's qualify(loop=True),
unmodified, with a wire from TRIG0 (uo_out[0]) to CAP0 (ui_in[0]), as a
jumper on a real board. With LOOP_TRACE set it logs every change of the
host line (ui_in[3]), the reply line (uo_out[4]), CAP0 and TRIG0 by clock.
--extract decodes the serial lines into bytes (8N1, 434 clocks a bit);
`make qualify` compares the result with docs/images/loop_trace.txt. The
picture splits the run into its five steps by the commands the host sent,
and reads the loop step's deadlines, pin edges and stamps from the trace.
"""
import os, re, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from meter_wave import decode, DIV  # noqa: E402  (the same 8N1 decoder)

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TRACE = os.path.join(ROOT, "docs", "images", "loop_trace.txt")
OUT = os.path.join(ROOT, "docs", "images", "loop_wave.svg")

BG, CARD, EDGE, FG, DIM = "#0b0e14", "#161b22", "#30363d", "#e9ecef", "#8b949e"
STEPS = [("link", "#c792ea"), ("clock", "#4f8cff"), ("step", "#f78c6c"), ("train", "#ffd166"), ("loop", "#3ddc97")]
PIN, CAP, BAD = "#ffd166", "#3ddc97", "#ff5d73"
FONT = "font-family='Inter,Segoe UI,Helvetica,Arial,sans-serif'"
LINE = re.compile(r"^t (\d+) (host|chip) ([0-9a-f]{2})$|^t (\d+) (cap|trig) ([01])$")


def extract(path):
    sig = {"rx": [], "tx": [], "cap": [], "trig": []}
    for f in (l.split() for l in open(path) if l.strip()):
        sig[f[2]].append((int(f[1]), int(f[3])))
    end = max(t for v in sig.values() for t, _ in v) + 20 * DIV
    lines = [(t, 0, f"t {t} host {b:02x}") for t, b in decode(sig["rx"], end)]
    lines += [(t, 1, f"t {t} chip {b:02x}") for t, b in decode(sig["tx"], end)]
    lines += [(t, 2, f"t {t} trig {l}") for t, l in sig["trig"] if t > 0]
    lines += [(t, 3, f"t {t} cap {l}") for t, l in sig["cap"] if t > 0]
    lines.sort(key=lambda x: (x[0], x[1]))
    return "\n".join(l for *_, l in lines) + "\n"


def parse(text):
    c = {"host": [], "chip": [], "cap": [], "trig": []}
    for n, line in enumerate(text.splitlines(), 1):
        m = LINE.match(line.strip())
        if not m:
            raise SystemExit(f"loop_wave: trace line {n} is not a trace line: {line!r}")
        if m.group(1):
            c[m.group(2)].append((int(m.group(1)), int(m.group(3), 16)))
        else:
            c[m.group(5)].append((int(m.group(4)), int(m.group(6))))
    return c


def transactions(c):
    """Each host command with its reply: (start, end, kind, reg, value)."""
    host, chip = c["host"], list(c["chip"])
    out, i = [], 0
    while i < len(host):
        t, cmd = host[i]
        if cmd == 0x01 and i + 5 < len(host):
            v = sum(host[i + 2 + k][1] << (8 * k) for k in range(4))
            kind, reg, i, n = "W", host[i + 1][1], i + 6, 1
        elif cmd == 0x02 and i + 1 < len(host):
            kind, reg, v, i, n = "R", host[i + 1][1], None, i + 2, 4
        elif cmd == 0x03:
            kind, reg, v, i, n = "P", None, None, i + 1, 2
        else:
            raise SystemExit(f"loop_wave: host byte 0x{cmd:02x} at clock {t} starts no command")
        if len(chip) < n:
            raise SystemExit(f"loop_wave: the command at clock {t} has no reply")
        rep, chip = chip[:n], chip[n:]
        if kind == "R":
            v = sum(b << (8 * k) for k, (_, b) in enumerate(rep))
        elif kind == "P":
            v = rep[1][1]
        out.append((t, rep[-1][0] + 10 * DIV, kind, reg, v))
    return out


def steps(tx):
    """Start index of each of the five steps, from the commands sent."""
    ping = next(i for i, x in enumerate(tx) if x[2] == "P")
    adj = next(i for i, x in enumerate(tx) if x[2] == "W" and x[3] == 8)
    pw = next(i for i, x in enumerate(tx) if x[2] == "W" and x[3] == 7)
    cfg = next(i for i, x in enumerate(tx) if x[2] == "W" and x[3] == 3)
    return [ping, ping + 1, adj - 1, pw, cfg]


def draw(text):
    c = parse(text)
    tx = transactions(c)
    st = steps(tx)
    loop0 = tx[st[4]][0]
    arms = [x for x in tx[st[4]:] if x[2] == "W" and x[3] == 4]
    rises = [t for t, l in c["trig"] if l == 1]
    falls = [t for t, l in c["trig"] if l == 0]
    crises = [t for t, l in c["cap"] if l == 1]
    pulses = [(r, f) for r, f in zip(rises, falls) if r > loop0]
    trains = [(r, f) for r, f in zip(rises, falls) if tx[st[3]][0] < r < loop0]
    evs = [x for x in tx[st[4]:] if x[2] == "R" and x[3] == 1]
    if len(arms) != len(pulses) or len(evs) != 2 * len(pulses):
        raise SystemExit(f"loop_wave: {len(arms)} deadlines, {len(pulses)} pulses, {len(evs)} events in the loop step")
    w, h = 1200, 400 + 26 * len(pulses) + 112
    b = [f"<text x='{w/2}' y='44' fill='{FG}' font-size='26' font-weight='700' text-anchor='middle'>Board qualification with a jumper: the chip times its own pulses</text>",
         f"<text x='{w/2}' y='70' fill='{DIM}' font-size='14' text-anchor='middle'>make qualify (test_board_qualify_loopback): tpctl.py qualify --loopback, unmodified, with a wire from TRIG0 to CAP0 · 50 MHz, 115,200 baud</text>",
         f"<text x='{w/2}' y='92' fill='{DIM}' font-size='13' text-anchor='middle'>the steps are told apart by the commands the host sent; every number is decoded from the simulation's serial bytes and pin edges</text>"]
    # panel 1: the whole run
    b.append(f"<rect x='24' y='108' width='{w-48}' height='196' rx='12' fill='{CARD}' stroke='{EDGE}'/>")
    t_end = tx[-1][1] + 20000
    x0, x1 = 150, 1150
    X = lambda t: x0 + t * (x1 - x0) / t_end
    bounds = [tx[i][0] for i in st] + [t_end]
    for k, ((name, col), a, z) in enumerate(zip(STEPS, bounds, bounds[1:])):
        b.append(f"<rect x='{X(a):.1f}' y='126' width='{X(z)-X(a):.1f}' height='18' fill='{col}' opacity='0.85'/>")
        if X(z) - X(a) > 40:
            b.append(f"<text x='{(X(a)+X(z))/2:.1f}' y='139' fill='#0b0e14' font-size='11' font-weight='700' text-anchor='middle'>{name}</text>")
    b.append(f"<text x='{x0-12}' y='139' fill='{FG}' font-size='12' font-weight='600' text-anchor='end'>step</text>")
    lanes = [("host → chip", 176), ("chip → host", 204), ("TRIG0", 238), ("CAP0", 268)]
    for name, y in lanes:
        b.append(f"<text x='{x0-12}' y='{y+4}' fill='{PIN if name == 'TRIG0' else CAP if name == 'CAP0' else FG}' font-size='12' font-weight='600' text-anchor='end'>{name}</text>")
    for t0, t1, *_ in tx:
        b.append(f"<rect x='{X(t0):.1f}' y='168' width='{max(X(t1)-X(t0), 0.6):.1f}' height='16' fill='#5a6270'/>")
    for t, _ in c["chip"]:
        b.append(f"<rect x='{X(t):.1f}' y='196' width='{max(X(t+10*DIV)-X(t), 0.6):.1f}' height='16' fill='#c792ea' opacity='0.8'/>")
    for name, y, rs in (("TRIG0", 238, list(zip(rises, falls))), ("CAP0", 268, list(zip(crises, [t for t, l in c['cap'] if l == 0])))):
        col = PIN if name == "TRIG0" else CAP
        b.append(f"<line x1='{x0}' y1='{y+8}' x2='{x1}' y2='{y+8}' stroke='{EDGE}'/>")
        for r, f in rs:
            b.append(f"<rect x='{X(r):.1f}' y='{y-8}' width='{max(X(f)-X(r), 2):.1f}' height='16' fill='{col}'/>")
    b.append(f"<text x='{x1}' y='292' fill='{DIM}' font-size='11' text-anchor='end'>bench clocks 0 to {t_end:,} · {len(trains)} train pulses (capture still off), then {len(pulses)} loop pulses</text>")
    # panel 2: the loop step, pulse by pulse
    b.append(f"<rect x='24' y='318' width='{w-48}' height='{h-342}' rx='12' fill='{CARD}' stroke='{EDGE}'/>")
    b.append(f"<text x='44' y='344' fill='{FG}' font-size='14' font-weight='700'>the loop step, pulse by pulse: each deadline, the edges at both pins, and the stamps the host read back</text>")
    cols = [60, 120, 270, 410, 540, 700, 850, 1010]
    heads = ["pulse", "deadline", "TRIG0 rises", "CAP0 rises", "rising stamp", "stamp − deadline", "falling stamp", "high (stamps)"]
    for x, t in zip(cols, heads):
        b.append(f"<text x='{x}' y='372' fill='{DIM}' font-size='12' font-weight='600'>{t}</text>")
    offs, highs, rstamps = [], [], []
    for k, (a, (r, f)) in enumerate(zip(arms, pulses)):
        e_r, e_f = evs[2 * k][4], evs[2 * k + 1][4]
        sr, sf = e_r & 0x07FF_FFFF, e_f & 0x07FF_FFFF
        if not (e_r >> 27) & 1 or (e_f >> 27) & 1:
            raise SystemExit(f"loop_wave: pulse {k}'s events are not a rising then a falling edge")
        cr = next(t for t in crises if t >= r)
        off = sr - (a[4] & 0x07FF_FFFF)
        offs.append(off); highs.append(sf - sr); rstamps.append(sr)
        y = 398 + 26 * k
        row = [f"{k}", f"{a[4]:,}", f"clock {r:,}", f"clock {cr:,} (+{cr - r})", f"{sr:,}", f"{off:+,}", f"{sf:,}", f"{sf - sr:,}"]
        for x, t in zip(cols, row):
            b.append(f"<text x='{x}' y='{y}' fill='{FG}' font-size='13'>{t}</text>")
    per = [(q - p) & 0x07FF_FFFF for p, q in zip(rstamps, rstamps[1:])]
    asked = [(q[4] - p[4]) & 0xFFFF_FFFF for p, q in zip(arms, arms[1:])]
    y = 398 + 26 * len(pulses) + 10
    same = len(set(offs)) == 1
    b.append(f"<text x='60' y='{y}' fill='{CAP if same else BAD}' font-size='13' font-weight='600'>"
             + (f"stamp − deadline = {offs[0]:+,} ticks on every pulse: the jumper and the capture path add a fixed delay, the number a board calibrates out"
                if same else "stamp − deadline differs between pulses") + "</text>")
    leads = {a[4] - r for a, (r, f) in zip(arms, pulses)}
    wires = {next(t for t in crises if t >= r) - r for r, f in pulses}
    if len(leads) == 1 and len(wires) == 1 and same:
        ld, wr = leads.pop(), wires.pop()
        b.append(f"<text x='60' y='{y + 48}' fill='{DIM}' font-size='12'>TRIG0 rises on its deadline tick every time (the timebase leads the bench's clock count by {ld:,}); the bench's wire adds {wr} clock and the capture {offs[0] - wr} more</text>")
    ok = per == asked
    b.append(f"<text x='60' y='{y + 24}' fill='{CAP if ok else BAD}' font-size='13'>periods from the stamps {', '.join(f'{p:,}' for p in per)} · asked {', '.join(f'{p:,}' for p in asked)} · high {', '.join(f'{x:,}' for x in highs)} ticks</text>")
    return (f"<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 {w} {h}' {FONT}>"
            f"<title>Board qualification with a loopback jumper (measured)</title>"
            f"<rect width='{w}' height='{h}' rx='16' fill='{BG}'/>{''.join(b)}</svg>\n")


def mutants(text, svg):
    lines = text.splitlines()
    caps = [l for l in lines if l.endswith(" cap 1")]
    t = int(caps[-1].split()[1])
    chip = [i for i, l in enumerate(lines) if " chip " in l]
    # the low byte of the last stamp read back: count the reply bytes before it
    used = 0
    for t0, t1, kind, reg, v in transactions(parse(text)):
        n = {"W": 1, "R": 4, "P": 2}[kind]
        if kind == "R" and reg == 1:
            stamp_byte = chip[used]
        used += n
    cases = [
        ("the picture is edited by hand", text, svg.replace("fixed delay", "short delay", 1)),
        ("the jumper is a clock slower once", text.replace(caps[-1], f"t {t + 1} cap 1"), svg),
        ("a stamp byte is wrong", "\n".join(l if i != stamp_byte else l[:-2] + ("00" if not l.endswith("00") else "01")
                                            for i, l in enumerate(lines)), svg),
        ("a loop pulse is missing", "\n".join(l for l in lines if l not in (
            next(x for x in reversed(lines) if x.endswith(" trig 1")),
            next(x for x in reversed(lines) if x.endswith(" trig 0")))), svg),
        ("a reply byte is lost", "\n".join(l for i, l in enumerate(lines) if i != chip[-1]), svg),
        ("a trace line is garbled", text.replace(" trig 1", " trig 2", 1), svg),
    ]
    bad = 0
    for name, t2, pic in cases:
        try:
            caught = draw(t2) != pic
            why = "picture and trace differ" if caught else ""
        except (SystemExit, StopIteration) as e:
            caught, why = True, str(e) or type(e).__name__
        print(f"  {'caught' if caught else 'MISSED'}  {name}  ({why[:70]})")
        bad += not caught
    print(f"loop_wave mutants: {len(cases) - bad}/{len(cases)} caught")
    return 1 if bad else 0


def main(argv):
    if argv[:1] == ["--extract"]:
        open(argv[2], "w").write(extract(argv[1]))
        return 0
    text = open(TRACE).read()
    svg = draw(text)
    if "--mutants" in argv:
        return mutants(text, svg)
    if "--check" in argv:
        if not os.path.exists(OUT) or open(OUT).read() != svg:
            print(f"loop_wave: {os.path.relpath(OUT, ROOT)} is stale or hand-edited: run python3 docs/tools/loop_wave.py")
            return 1
        print("loop_wave: picture up to date with the trace")
        return 0
    open(OUT, "w").write(svg)
    print(f"loop_wave: wrote {os.path.relpath(OUT, ROOT)} ({len(svg)//1024} KB)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
