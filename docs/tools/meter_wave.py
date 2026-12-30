#!/usr/bin/env python3
"""meter_wave.py — draw docs/images/meter_wave.svg: the host's wave meter
(tpctl.py freq / Tiqora.measure_wave) at the pins, from a real simulation.

    python3 docs/tools/meter_wave.py --extract SLOW_RAW FAST_RAW OUT
                                             decode the bench's raw pin logs
    python3 docs/tools/meter_wave.py           write the SVG
    python3 docs/tools/meter_wave.py --check   exit 1 if the SVG is stale
    python3 docs/tools/meter_wave.py --mutants show the check catches broken copies

`make wave` runs the cocotb tests test_wave_meter (a 120,000-clock wave,
40,000 high, on CAP0) and test_wave_meter_too_fast (a 10,000-clock wave),
each driving the chip with tpctl's measure_wave, unmodified. With
METER_TRACE and METER_FAST_TRACE set, they log every change of the host
line (ui_in[3]), the reply line (uo_out[4]) and CAP0 (ui_in[0]) by clock.
--extract decodes the serial lines into bytes (8N1, 434 clocks a bit);
`make wave` compares the result with docs/images/meter_trace.txt. The
picture pairs each command with its reply, decodes the events the chip
returned, and computes period, high time and frequency from their
timestamps itself: nothing in it is typed in by hand.
"""
import os, re, sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TRACE = os.path.join(ROOT, "docs", "images", "meter_trace.txt")
OUT = os.path.join(ROOT, "docs", "images", "meter_wave.svg")
DIV = 434                       # clocks a serial bit, fixed in the silicon
CLOCK_HZ = 50_000_000

BG, CARD, EDGE, FG, DIM = "#0b0e14", "#161b22", "#30363d", "#e9ecef", "#8b949e"
CFG, EVT, POLL, REPLY, PIN, BAD = "#f78c6c", "#3ddc97", "#5a6270", "#c792ea", "#ffd166", "#ff5d73"
FONT = "font-family='Inter,Segoe UI,Helvetica,Arial,sans-serif'"
LINE = re.compile(r"^(case (slow|fast)|t (\d+) (host|chip) ([0-9a-f]{2})|t (\d+) cap ([01]))$")


def decode(changes, end):
    """8N1 bytes from a list of (clock, level); returns [(start clock, byte)]."""
    def level(n):
        v = 1
        for t, l in changes:
            if t > n:
                break
            v = l
        return v
    out = []
    for t, l in changes:
        if l == 0 and (not out or t >= out[-1][0] + 10 * DIV - DIV // 2):
            b = sum(level(t + DIV * (3 + 2 * k) // 2) << k for k in range(8))
            if level(t + DIV * 19 // 2) != 1:
                raise SystemExit(f"meter_wave: no stop bit for the byte at clock {t}")
            out.append((t, b))
    return [(t, b) for t, b in out if t + 10 * DIV <= end]


def extract_one(path, name):
    sig = {"rx": [], "tx": [], "cap": []}
    for f in (l.split() for l in open(path) if l.strip()):
        sig[f[2]].append((int(f[1]), int(f[3])))
    end = max(t for v in sig.values() for t, _ in v) + 20 * DIV
    lines = [(t, f"t {t} host {b:02x}") for t, b in decode(sig["rx"], end)]
    lines += [(t, f"t {t} chip {b:02x}") for t, b in decode(sig["tx"], end)]
    lines += [(t, f"t {t} cap {l}") for t, l in sig["cap"]]
    lines.sort(key=lambda x: x[0])
    return f"case {name}\n" + "\n".join(l for _, l in lines) + "\n"


def parse(text):
    cases, cur = {}, None
    for n, line in enumerate(text.splitlines(), 1):
        m = LINE.match(line.strip())
        if not m:
            raise SystemExit(f"meter_wave: trace line {n} is not a trace line: {line!r}")
        if m.group(2):
            cur = cases[m.group(2)] = {"host": [], "chip": [], "cap": []}
        elif cur is None:
            raise SystemExit("meter_wave: the trace must start with a case line")
        elif m.group(3):
            cur[m.group(4)].append((int(m.group(3)), int(m.group(5), 16)))
        else:
            cur["cap"].append((int(m.group(6)), int(m.group(7))))
    if set(cases) != {"slow", "fast"}:
        raise SystemExit("meter_wave: the trace needs a slow and a fast case")
    return cases


def transactions(c):
    """Each host command with its reply: (start, end, kind, reg, value)."""
    host, chip = c["host"], list(c["chip"])
    out, i = [], 0
    while i < len(host):
        t, cmd = host[i]
        if cmd == 0x01 and i + 5 < len(host):
            v = sum(host[i + 2 + k][1] << (8 * k) for k in range(4))
            reg, i, n = host[i + 1][1], i + 6, 1
        elif cmd == 0x02 and i + 1 < len(host):
            reg, v, i, n = host[i + 1][1], None, i + 2, 4
        else:
            raise SystemExit(f"meter_wave: host byte 0x{cmd:02x} at clock {t} starts no command")
        if len(chip) < n:
            break                       # the bench stopped before the reply
        rep, chip = chip[:n], chip[n:]
        if cmd == 0x02:
            v = sum(b << (8 * k) for k, (_, b) in enumerate(rep))
        out.append((t, rep[-1][0] + 10 * DIV, "W" if cmd == 0x01 else "R", reg, v))
    return out


def events(tx):
    """The events read from the queue: (read end, channel, rising, stamp)."""
    return [(e, (v >> 28) & 7, (v >> 27) & 1, v & 0x07FF_FFFF)
            for _, e, k, reg, v in tx if k == "R" and reg == 1]


def wave(evs, periods=3):
    """Period and high time from the last 2*periods+1 stamps, as tpctl does:
    starting at the first rising edge."""
    st = [(r, s) for _, _, r, s in evs]
    while st and not st[0][0]:
        st = st[1:]
    st = st[:2 * periods + 1]
    if len(st) < 2 * periods + 1 or any(a[0] == b[0] for a, b in zip(st, st[1:])):
        raise SystemExit("meter_wave: the stamps do not alternate rising and falling")
    per = [(st[2 * k + 2][1] - st[2 * k][1]) & 0x07FF_FFFF for k in range(periods)]
    hi = [(st[2 * k + 1][1] - st[2 * k][1]) & 0x07FF_FFFF for k in range(periods)]
    return per, hi


def draw(text):
    cases = parse(text)
    slow, fast = cases["slow"], cases["fast"]
    txs, txf = transactions(slow), transactions(fast)
    evs = events(txs)
    per, hi = wave(evs)
    edges = [(t, l) for t, l in slow["cap"]]
    w, h = 1200, 820
    b = [f"<text x='{w/2}' y='44' fill='{FG}' font-size='26' font-weight='700' text-anchor='middle'>The wave meter: the chip stamps the edges, the host only reads them</text>",
         f"<text x='{w/2}' y='70' fill='{DIM}' font-size='14' text-anchor='middle'>make wave (test_wave_meter, test_wave_meter_too_fast): tpctl.py measure_wave, unmodified, at the pins · 50 MHz, 115,200 baud</text>",
         f"<text x='{w/2}' y='92' fill='{DIM}' font-size='13' text-anchor='middle'>every number below is decoded from the serial bytes and pin edges of the simulation</text>"]

    def lanes(y0, c, tx, title, t_end):
        x0, x1 = 150, 1150
        X = lambda t: x0 + t * (x1 - x0) / t_end
        b.append(f"<text x='44' y='{y0}' fill='{FG}' font-size='14' font-weight='700'>{title}</text>")
        b.append(f"<text x='{x1}' y='{y0}' fill='{DIM}' font-size='11' text-anchor='end'>bench clocks 0 to {t_end:,}</text>")
        ys = {"CAP0": y0 + 34, "host → chip": y0 + 74, "chip → host": y0 + 106}
        for name, y in ys.items():
            b.append(f"<text x='{x0-12}' y='{y+4}' fill='{PIN if name == 'CAP0' else FG}' font-size='12' font-weight='600' text-anchor='end'>{name}</text>")
        # the pin, as a square wave
        y = ys["CAP0"]
        pts, lvl = [], 0
        for t, l in c["cap"]:
            if t > t_end:
                break
            pts += [f"{X(t):.1f},{y + 10 - 20 * lvl}", f"{X(t):.1f},{y + 10 - 20 * l}"]
            lvl = l
        pts.append(f"{x1},{y + 10 - 20 * lvl}")
        b.append(f"<polyline points='{x0},{y+10} {' '.join(pts)}' fill='none' stroke='{PIN}' stroke-width='1.4'/>")
        for t0, t1, k, reg, v in tx:
            if t0 > t_end:
                break
            col = CFG if k == "W" else (EVT if reg == 1 else POLL)
            b.append(f"<rect x='{X(t0):.1f}' y='{ys['host → chip']-10}' width='{max(X(t1)-X(t0), 1.2):.1f}' height='20' fill='{col}' opacity='0.9'/>")
        for t, _ in c["chip"]:
            if t > t_end:
                break
            b.append(f"<rect x='{X(t):.1f}' y='{ys['chip → host']-10}' width='{max(X(t + 10*DIV)-X(t), 0.8):.1f}' height='20' fill='{REPLY}' opacity='0.8'/>")
        return X, ys

    # panel 1: the slow wave
    t_end = max(e for e, *_ in evs) + 6000
    b.append(f"<rect x='24' y='108' width='{w-48}' height='196' rx='12' fill='{CARD}' stroke='{EDGE}'/>")
    X, ys = lanes(134, slow, txs, f"a {per[0]:,}-clock wave, {hi[0]:,} high: measured exactly", t_end)
    for e, ch, r, s in evs:
        b.append(f"<line x1='{X(e):.1f}' y1='{ys['host → chip']+12}' x2='{X(e):.1f}' y2='{ys['chip → host']+14}' stroke='{EVT}' stroke-width='1'/>")
    ly = 286
    for i, (lab, col) in enumerate([("write CFG (capture on, both edges)", CFG), ("read EVENT (one stamped edge)", EVT), ("read STAT (anything queued?)", POLL), ("the chip's replies", REPLY)]):
        lx = 60 + i * 270
        b.append(f"<rect x='{lx}' y='{ly-10}' width='14' height='12' fill='{col}'/><text x='{lx+20}' y='{ly}' fill='{DIM}' font-size='12'>{lab}</text>")
    # table of the events
    b.append(f"<rect x='24' y='318' width='{w-48}' height='286' rx='12' fill='{CARD}' stroke='{EDGE}'/>")
    cols = [60, 140, 290, 470, 660, 870]
    heads = ["event", "edge", "stamp (ticks)", "pin edge (clock)", "stamp − pin edge", "read by the host at"]
    for x, t in zip(cols, heads):
        b.append(f"<text x='{x}' y='346' fill='{DIM}' font-size='12' font-weight='600'>{t}</text>")
    pin_edges = [t for t, l in edges]
    offs = []
    for k, (e, ch, r, s) in enumerate(evs):
        # the pin edge this stamp belongs to: the last edge of that sense before the read
        cand = [t for t, l in edges if l == r and t < e]
        pe = cand[-1] if cand else None
        if pe is not None:
            offs.append(s - pe)
        y = 370 + 22 * k
        row = [f"{k}", "rising" if r else "falling", f"{s:,}", f"{pe:,}" if pe is not None else "?",
               f"{s - pe:,}" if pe is not None else "?", f"clock {e:,} ({e - pe:,} later)" if pe is not None else f"clock {e:,}"]
        for x, t in zip(cols, row):
            b.append(f"<text x='{x}' y='{y}' fill='{FG}' font-size='13'>{t}</text>")
    yb = 370 + 22 * len(evs) + 8
    same = len(set(offs)) == 1 and len(offs) == len(evs)
    b.append(f"<text x='60' y='{yb}' fill='{EVT if same else BAD}' font-size='13' font-weight='600'>"
             + (f"stamp − pin edge = {offs[0]:,} for all {len(evs)} events: a fixed offset, so every difference between stamps is exact"
                if same else "stamp − pin edge is not the same for every event") + "</text>")
    f_hz = CLOCK_HZ * len(per) / sum(per)
    b.append(f"<text x='60' y='{yb + 24}' fill='{FG}' font-size='13'>from the stamps: periods {', '.join(f'{p:,}' for p in per)} · high {', '.join(f'{x:,}' for x in hi)}"
             f" → {f_hz:,.3f} Hz, {100 * sum(hi) / sum(per):.1f}% duty at 50 MHz</text>")
    # panel 2: too fast
    sts = [(e, v) for _, e, k, reg, v in txf if k == "R" and reg == 2]
    ovf = next((e for e, v in sts if (v >> 6) & 1), None)
    t_end2 = (ovf or txf[-1][1]) + 8000
    b.append(f"<rect x='24' y='618' width='{w-48}' height='{h-642}' rx='12' fill='{CARD}' stroke='{EDGE}'/>")
    nf = [t for t, l in fast["cap"] if t <= t_end2]
    per_f = (nf[2] - nf[0]) if len(nf) > 2 else 0
    X2, ys2 = lanes(644, fast, txf, f"a {per_f:,}-clock wave is too fast for the link: LostEdge, not a wrong frequency", t_end2)
    if ovf is not None:
        b.append(f"<line x1='{X2(ovf):.1f}' y1='{ys2['CAP0']-14}' x2='{X2(ovf):.1f}' y2='{ys2['chip → host']+22}' stroke='{BAD}' stroke-width='2'/>")
        on = max(e for _, e, k, reg, v in txf if k == "W" and reg == 3 and v and e <= ovf)
        n_in = sum(1 for t, l in fast["cap"] if on < t <= ovf)
        n_rd = sum(1 for _, e, k, reg, v in txf if k == "R" and reg == 1 and e <= ovf)
        b.append(f"<line x1='{X2(on):.1f}' y1='{ys2['CAP0']-14}' x2='{X2(on):.1f}' y2='{ys2['host → chip']+12}' stroke='{CFG}' stroke-width='1.5' stroke-dasharray='4 3'/>")
        b.append(f"<text x='{X2(ovf)-6:.1f}' y='{ys2['chip → host']+36}' fill='{BAD}' font-size='12' font-weight='600' text-anchor='end'>capture on at clock {on:,} (dashed); {n_in} edges reach the 2-event queue by the STAT read that reports OVERFLOW ({n_rd} events read)</text>")
    else:
        b.append(f"<text x='60' y='{h-34}' fill='{BAD}' font-size='13'>no overflow seen</text>")
    return (f"<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 {w} {h}' {FONT}>"
            f"<title>Wave meter (measured, make wave)</title>"
            f"<rect width='{w}' height='{h}' rx='16' fill='{BG}'/>{''.join(b)}</svg>\n")


def mutants(text, svg):
    lines = text.splitlines()
    fast_at = lines.index("case fast")
    edge = [l for l in lines[1:fast_at] if l.endswith(" cap 0")][1]
    t = int(edge.split()[1])
    chip = [i for i, l in enumerate(lines[:fast_at]) if " chip " in l]
    cases = [
        ("the picture is edited by hand", text, svg.replace("% duty", "% high", 1)),
        ("a pin edge moves a clock", text.replace(edge, f"t {t + 1} cap 0"), svg),
        ("a stamp byte is wrong", "\n".join(l if i != chip[-3] else l[:-2] + ("00" if not l.endswith("00") else "01")
                                            for i, l in enumerate(lines)), svg),
        ("the overflow is never reported", "\n".join(l[:-2] + "00" if i > fast_at and " chip " in l else l
                                                     for i, l in enumerate(lines)), svg),
        ("the fast case is missing", "\n".join(lines[:fast_at]), svg),
        ("a trace line is garbled", text.replace(" cap 1", " cap 2", 1), svg),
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
    print(f"meter_wave mutants: {len(cases) - bad}/{len(cases)} caught")
    return 1 if bad else 0


def main(argv):
    if argv[:1] == ["--extract"]:
        open(argv[3], "w").write(extract_one(argv[1], "slow") + extract_one(argv[2], "fast"))
        return 0
    text = open(TRACE).read()
    svg = draw(text)
    if "--mutants" in argv:
        return mutants(text, svg)
    if "--check" in argv:
        if not os.path.exists(OUT) or open(OUT).read() != svg:
            print(f"meter_wave: {os.path.relpath(OUT, ROOT)} is stale or hand-edited: run python3 docs/tools/meter_wave.py")
            return 1
        print("meter_wave: picture up to date with the trace")
        return 0
    open(OUT, "w").write(svg)
    print(f"meter_wave: wrote {os.path.relpath(OUT, ROOT)} ({len(svg)//1024} KB)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
