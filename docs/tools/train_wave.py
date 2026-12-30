#!/usr/bin/env python3
"""train_wave.py — draw docs/images/train_wave.svg: a pulse train sent by
the host over the serial link, from a real simulation of this chip.

    python3 docs/tools/train_wave.py --extract test/train_raw.txt OUT
                                             decode the bench's raw pin log
    python3 docs/tools/train_wave.py           write the SVG
    python3 docs/tools/train_wave.py --check   exit 1 if the SVG is stale
    python3 docs/tools/train_wave.py --mutants show the check catches broken copies

`make wave` runs the cocotb test test_pulse_train, which drives the chip
with tpctl's Tiqora.pulse_train, unmodified: four pulses on TRIG0 at the
shortest period the 115,200-baud link allows. With PULSE_TRACE set, the
test logs every change of the host line (ui_in[3]), the reply line
(uo_out[4]) and TRIG0 (uo_out[0]), by clock. --extract decodes the two
serial lines into bytes (8N1, 434 clocks a bit) and keeps TRIG0's edges;
`make wave` compares that with docs/images/train_trace.txt. Everything the
picture says (deadlines, gaps, widths, how far ahead each deadline was
written) is read from that trace.
"""
import os, re, sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TRACE = os.path.join(ROOT, "docs", "images", "train_trace.txt")
OUT = os.path.join(ROOT, "docs", "images", "train_wave.svg")
DIV = 434                       # clocks a serial bit, fixed in the silicon
REGS = {0: "TIME", 1: "EVENT", 2: "STAT", 3: "CFG", 4: "CMP0", 5: "CMP1", 7: "PW", 8: "ADJ", 9: "RATE", 10: "PULSE"}

BG, CARD, EDGE, FG, DIM = "#0b0e14", "#161b22", "#30363d", "#e9ecef", "#8b949e"
ARM, READ, POLL, REPLY, PIN, SET = "#3ddc97", "#4f8cff", "#5a6270", "#c792ea", "#ffd166", "#f78c6c"
FONT = "font-family='Inter,Segoe UI,Helvetica,Arial,sans-serif'"
LINE = re.compile(r"^(period (\d+)|t (\d+) (host|chip) ([0-9a-f]{2})|t (\d+) trig ([01]))$")


def decode(changes, end):
    """8N1 bytes from a list of (clock, level); returns [(start clock, byte)]."""
    def level(n):
        v = 1
        for t, l in changes:
            if t > n:
                break
            v = l
        return v
    out, i = [], 0
    while i < len(changes):
        t, l = changes[i]
        if l == 0 and (not out or t >= out[-1][0] + 10 * DIV - DIV // 2):
            b = sum(level(t + DIV * (3 + 2 * k) // 2) << k for k in range(8))
            if level(t + DIV * 19 // 2) != 1:
                raise SystemExit(f"train_wave: no stop bit for the byte at clock {t}")
            out.append((t, b))
        i += 1
    out = [(t, b) for t, b in out if t + 10 * DIV <= end]
    return out


def extract(path):
    raw = [l.split() for l in open(path) if l.strip()]
    period = int(raw[0][1])
    sig = {"rx": [], "tx": [], "trig": []}
    for f in raw[1:]:
        sig[f[2]].append((int(f[1]), int(f[3])))
    end = max(t for v in sig.values() for t, _ in v) + 20 * DIV
    lines = [(t, f"t {t} host {b:02x}") for t, b in decode(sig["rx"], end)]
    lines += [(t, f"t {t} chip {b:02x}") for t, b in decode(sig["tx"], end)]
    lines += [(t, f"t {t} trig {l}") for t, l in sig["trig"] if t > 0]
    lines.sort(key=lambda x: x[0])
    return f"period {period}\n" + "\n".join(l for _, l in lines) + "\n"


def parse(text):
    period, host, chip, trig = None, [], [], []
    for n, line in enumerate(text.splitlines(), 1):
        m = LINE.match(line.strip())
        if not m:
            raise SystemExit(f"train_wave: trace line {n} is not a trace line: {line!r}")
        if m.group(2):
            period = int(m.group(2))
        elif m.group(3):
            (host if m.group(4) == "host" else chip).append((int(m.group(3)), int(m.group(5), 16)))
        else:
            trig.append((int(m.group(6)), int(m.group(7))))
    if period is None:
        raise SystemExit("train_wave: the trace has no period line")
    return period, host, chip, trig


def frames(host):
    """Host commands: (start clock, end clock, kind, register, value)."""
    out, i = [], 0
    while i < len(host):
        t, c = host[i]
        if c == 0x01 and i + 5 < len(host):
            v = sum(host[i + 2 + k][1] << (8 * k) for k in range(4))
            out.append((t, host[i + 5][0] + 10 * DIV, "W", host[i + 1][1], v))
            i += 6
        elif c == 0x02 and i + 1 < len(host):
            out.append((t, host[i + 1][0] + 10 * DIV, "R", host[i + 1][1], None))
            i += 2
        else:
            raise SystemExit(f"train_wave: host byte 0x{c:02x} at clock {t} starts no command")
    return out


def pulses(trig):
    rises = [t for t, l in trig if l == 1]
    falls = [t for t, l in trig if l == 0]
    if len(rises) != len(falls) or any(f <= r for r, f in zip(rises, falls)):
        raise SystemExit("train_wave: TRIG0 edges do not pair up")
    return list(zip(rises, falls))


def draw(text):
    period, host, chip, trig = parse(text)
    cmds = frames(host)
    pp = pulses(trig)
    arms = [c for c in cmds if c[2] == "W" and c[3] == 4]
    pw = [c for c in cmds if c[2] == "W" and c[3] == 7]
    if len(arms) != len(pp):
        raise SystemExit(f"train_wave: {len(arms)} deadlines written, {len(pp)} pulses")
    offs = {r - a[4] for (r, _), a in zip(pp, arms)}
    w, h = 1200, 566
    b = [f"<text x='{w/2}' y='44' fill='{FG}' font-size='26' font-weight='700' text-anchor='middle'>A pulse train from the host, every edge on its tick</text>",
         f"<text x='{w/2}' y='70' fill='{DIM}' font-size='14' text-anchor='middle'>make wave (test_pulse_train): tpctl.py pulse_train, unmodified, at the pins · 50 MHz, 115,200 baud · period = min_train_period() = {period:,} clocks</text>",
         f"<text x='{w/2}' y='92' fill='{DIM}' font-size='13' text-anchor='middle'>the chip holds one deadline per channel, so the host writes the next one only after the last has fired; every number below is measured from the simulation</text>"]
    b.append(f"<rect x='24' y='108' width='{w-48}' height='236' rx='12' fill='{CARD}' stroke='{EDGE}'/>")
    t_end = max(pp[-1][1], cmds[-1][1], chip[-1][0] + 10 * DIV) + 4000
    x0, x1 = 150, 1150
    X = lambda t: x0 + t * (x1 - x0) / t_end
    lanes = [("host → chip", 150), ("chip → host", 196), ("TRIG0", 262)]
    for name, y in lanes:
        b.append(f"<text x='{x0-12}' y='{y+5}' fill='{FG if name != 'TRIG0' else PIN}' font-size='12' font-weight='600' text-anchor='end'>{name}</text>")
        b.append(f"<line x1='{x0}' y1='{y+12}' x2='{x1}' y2='{y+12}' stroke='{EDGE}'/>")
    for t0, t1, kind, reg, v in cmds:
        col = (ARM if reg == 4 else SET) if kind == "W" else (READ if reg == 0 else POLL)
        b.append(f"<rect x='{X(t0):.1f}' y='140' width='{max(X(t1)-X(t0), 1.2):.1f}' height='20' fill='{col}' opacity='0.9'/>")
    for t, _ in chip:
        b.append(f"<rect x='{X(t):.1f}' y='186' width='{max(X(t + 10*DIV)-X(t), 1):.1f}' height='20' fill='{REPLY}' opacity='0.8'/>")
    for k, ((r, f), a) in enumerate(zip(pp, arms)):
        b.append(f"<rect x='{X(r):.1f}' y='242' width='{max(X(f)-X(r), 2):.1f}' height='28' fill='{PIN}'/>")
        b.append(f"<path d='M{X(a[1]):.1f},162 C{X(a[1]):.1f},210 {X(r):.1f},200 {X(r):.1f},240' fill='none' stroke='{ARM}' stroke-width='1' stroke-dasharray='3 3'/>")
        b.append(f"<text x='{X(r):.1f}' y='290' fill='{PIN}' font-size='11' text-anchor='middle'>edge {k}</text>")
    for (r0, _), (r1, _) in zip(pp, pp[1:]):
        xm = (X(r0) + X(r1)) / 2
        b.append(f"<line x1='{X(r0)+3:.1f}' y1='236' x2='{X(r1)-3:.1f}' y2='236' stroke='{DIM}' stroke-width='1'/>")
        b.append(f"<text x='{xm:.1f}' y='231' fill='{FG}' font-size='11' text-anchor='middle'>{r1 - r0:,} clocks</text>")
    ly = 320
    for i, (lab, col) in enumerate([("write PW (once)", SET), ("write CMP0 (the next deadline)", ARM), ("read TIME (still ahead?)", READ), ("read STAT (fired yet?)", POLL), ("the chip's replies", REPLY)]):
        lx = 60 + i * 220
        b.append(f"<rect x='{lx}' y='{ly-10}' width='14' height='12' fill='{col}'/><text x='{lx+20}' y='{ly}' fill='{DIM}' font-size='12'>{lab}</text>")
    b.append(f"<text x='{x1}' y='132' fill='{DIM}' font-size='11' text-anchor='end'>bench clocks 0 to {t_end:,} (0 is 10 clocks after reset ends)</text>")
    # table
    b.append(f"<rect x='24' y='358' width='{w-48}' height='{h-382}' rx='12' fill='{CARD}' stroke='{EDGE}'/>")
    cols = [60, 140, 330, 520, 720, 900, 1060]
    heads = ["edge", "deadline written", "write ends (clock)", "edge rises (clock)", "written ahead by", "gap to the last", "width"]
    for x, t in zip(cols, heads):
        b.append(f"<text x='{x}' y='388' fill='{DIM}' font-size='12' font-weight='600'>{t}</text>")
    for k, ((r, f), a) in enumerate(zip(pp, arms)):
        y = 416 + 26 * k
        row = [f"{k}", f"CMP0 = {a[4]:,}", f"{a[1]:,}", f"{r:,}", f"{r - a[1]:,} clocks",
               "first" if k == 0 else f"{r - pp[k-1][0]:,} clocks", f"{f - r} clocks"]
        for x, t in zip(cols, row):
            b.append(f"<text x='{x}' y='{y}' fill='{FG}' font-size='13'>{t}</text>")
    note = (f"the timebase runs {-next(iter(offs)):,} ahead of the bench clock, so all {len(pp)} edges rise on exactly the tick they were given"
            if len(offs) == 1 else "edge clock − deadline differs between edges")
    widths = sorted({f - r for r, f in pp})
    pwtxt = f" · PW written once as {pw[0][4]}; every pulse {widths[0]} clocks wide" if pw and len(widths) == 1 else ""
    b.append(f"<text x='60' y='{416 + 26*len(pp) + 14}' fill='{ARM if len(offs) == 1 else '#ff5d73'}' font-size='13' font-weight='600'>{note}{pwtxt}</text>")
    return (f"<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 {w} {h}' {FONT}>"
            f"<title>Host pulse train (measured, make wave)</title>"
            f"<rect width='{w}' height='{h}' rx='16' fill='{BG}'/>{''.join(b)}</svg>\n")


def mutants(text, svg):
    lines = text.splitlines()
    rise = next(l for l in lines if l.endswith(" trig 1"))
    t = int(rise.split()[1])
    arm = next(i for i, l in enumerate(lines) if l.endswith(" host 04")
               and lines[i - 1].endswith(" host 01"))
    cases = [
        ("the picture is edited by hand", text, svg.replace(" clocks wide", " clocks long", 1)),
        ("an edge rises a clock late", text.replace(rise, f"t {t + 1} trig 1"), svg),
        ("a deadline byte is wrong", "\n".join(l if i != arm + 1 else l[:-2] + "ff" for i, l in enumerate(lines)), svg),
        ("a pulse is missing", "\n".join(l for l in lines if not l.startswith(rise.split(" trig")[0] + " trig")
                                         and l != next(x for x in lines if x.endswith(" trig 0"))), svg),
        ("a host byte is lost", "\n".join(l for i, l in enumerate(lines) if i != arm), svg),
        ("a trace line is garbled", text.replace(" trig 1", " trig 2", 1), svg),
    ]
    bad = 0
    for name, t2, pic in cases:
        try:
            caught = draw(t2) != pic
            why = "picture and trace differ" if caught else ""
        except SystemExit as e:
            caught, why = True, str(e)
        print(f"  {'caught' if caught else 'MISSED'}  {name}  ({why[:70]})")
        bad += not caught
    print(f"train_wave mutants: {len(cases) - bad}/{len(cases)} caught")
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
            print(f"train_wave: {os.path.relpath(OUT, ROOT)} is stale or hand-edited: run python3 docs/tools/train_wave.py")
            return 1
        print("train_wave: picture up to date with the trace")
        return 0
    open(OUT, "w").write(svg)
    print(f"train_wave: wrote {os.path.relpath(OUT, ROOT)} ({len(svg)//1024} KB)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
