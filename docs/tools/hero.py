#!/usr/bin/env python3
"""hero.py — the README's opening banner, drawn from the repository's own data.

Shared unchanged by tiqora-skywater130 and tinytapeout-tiqora. Writes
docs/images/hero.svg from docs/hero.json (the words) and three measured or
recorded files (the pictures):

  * the die: docs/site/site.json die_um, with the Tiny Tapeout tiles from
    docs/site/data/atlas.json, and inside it every module of the tile build
    packed by its measured own-cell area (atlas "area", Yosys), coloured by its
    atlas category. The packing is to scale in area, not the placement; the
    banner says so;
  * the colour key: the categories that actually occur in the tile build;
  * the pulse: TRIG0 as tb_tour.sv recorded it inside sync_compare
    (docs/site/data/schematic.json), rising on the recorded deadline tick.

Every number in the words must sit inside a "cite" string that appears word for
word in README.md, as on the feature cards (docs/tools/cards.py). Colours come from
docs/tools/spectrum.py. The SVG follows the reader's light or dark setting, and its
slow colour drift, entrance and moving dot stop under prefers-reduced-motion.
Deterministic: the same data gives the same bytes.

    python3 docs/tools/hero.py            write docs/images/hero.svg
    python3 docs/tools/hero.py --check    the file matches the data, and the cites hold
    python3 docs/tools/hero.py --mutants  prove --check catches broken words and pictures
"""
import copy
import json
import pathlib
import re
import sys
from html import escape

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import spectrum  # noqa: E402
from blueprint import squarify  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parents[2]
OUT = ROOT / "docs/images/hero.svg"
W, H = 1200, 460
FONT = "-apple-system, BlinkMacSystemFont, 'Segoe UI', Helvetica, Arial, sans-serif"
MONO = "ui-monospace, SFMono-Regular, Menlo, Consolas, monospace"
NUM = re.compile(r"(?<![A-Za-z0-9])(?:\d[\d,.]*\d|\d)(?![A-Za-z])")


def load(p):
    return json.loads((ROOT / p).read_text())


def style():
    light, dark = spectrum.css_vars()
    return (
        "svg{--bg:#ffffff;--edge:#d0d7de;--ink:#1f2328;--ink2:#59636e;--glow:.20;" + light + "}"
        "@media (prefers-color-scheme:dark){svg{--bg:#0d1117;--edge:#3d444d;--ink:#e6edf3;--ink2:#9198a1;--glow:.32;"
        + dark + "}}"
        f".bg{{fill:var(--bg);stroke:var(--edge)}}.t{{font:800 var(--ts) {FONT};letter-spacing:-2px}}"
        f".tag{{font:500 25px {FONT};fill:var(--ink)}}.eb{{font:600 15px {FONT};fill:var(--h-interface)}}"
        f".p{{font:600 15px {FONT}}}.m{{font:500 12.5px {MONO};fill:var(--ink2)}}.k{{font:500 13px {FONT};fill:var(--ink2)}}"
        ".edge{fill:none;stroke:var(--ink2);stroke-width:1.5}.tile{stroke:var(--ink2);stroke-width:1;stroke-dasharray:4 4;opacity:.7}"
        ".blk{stroke:var(--bg);stroke-width:1.5}.wave{fill:none;stroke:var(--h-timing-f);stroke-width:3;stroke-linejoin:round}"
        ".mark{stroke:var(--h-timing);stroke-width:1.5;stroke-dasharray:3 3}"
        ".dot{fill:var(--h-timing-f)}.au{opacity:var(--glow)}"
        + "".join(f".c-{k}{{fill:var(--h-{k}-f)}}.s-{k}{{stop-color:var(--h-{k})}}"
                  f".pl-{k} rect{{fill:var(--h-{k}-w);stroke:var(--h-{k}-f)}}.pl-{k} text{{fill:var(--h-{k})}}"
                  for k in spectrum.ORDER)
        + "@media (prefers-reduced-motion:reduce){.dot{display:none}}"
        "@media (prefers-reduced-motion:no-preference){"
        ".au{animation:drift 22s ease-in-out infinite alternate}.au2{animation-duration:29s;animation-direction:alternate-reverse}"
        "@keyframes drift{to{transform:translate(46px,-24px)}}"
        ".blk{opacity:0;animation:rise .7s cubic-bezier(.23,1,.32,1) forwards;animation-delay:calc(var(--d,0)*70ms + 300ms)}"
        "@keyframes rise{from{opacity:0}to{opacity:1}}"
        ".wave{stroke-dasharray:1;stroke-dashoffset:1;animation:draw 1.6s cubic-bezier(.23,1,.32,1) .6s forwards}"
        "@keyframes draw{to{stroke-dashoffset:0}}}"
    )


def tile_modules(atlas):
    """(module, area, category) for every module the tile build contains, largest first."""
    area = atlas["area"]["modules_um2"]
    cat = {}
    for b in atlas["blocks"]:
        if "tile" in b["builds"]:
            cat.setdefault(b["module"], b["category"])
    mods = [(m, area[m], cat[m]) for m in cat if area.get(m, 0) > 0]
    return sorted(mods, key=lambda t: (-t[1], t[0]))


def cite_errors(cfg, readme):
    errs = []
    for c in cfg.get("cite", []):
        if c not in readme:
            errs.append(f"cite not in README.md: {c!r}")
    words = [cfg["eyebrow"], cfg["tagline"]] + [p["text"] for p in cfg["pills"]]
    for line in words:
        rest = line
        for c in cfg.get("cite", []):
            rest = rest.replace(c, " ")
        for n in NUM.findall(rest):
            errs.append(f"{n!r} in {line!r} is not inside a cite")
    for p in cfg["pills"]:
        if p["hue"] not in spectrum.HUES:
            errs.append(f"pill {p['text']!r}: unknown hue {p['hue']!r}")
    return errs


def render(cfg, atlas, site, sch):
    errs = []
    o = []
    # ---- background and the colour drift
    o.append(f"<rect class=bg x=.5 y=.5 width={W - 1} height={H - 1} rx=22/>")
    o.append("<g clip-path='url(#clip)'>")
    for k, (cx, cy, r, cls) in zip(("interface", "control", "timing", "memory"),
                                   ((120, 40, 300, "au"), (640, -40, 280, "au au2"),
                                    (1120, 470, 330, "au"), (420, 520, 300, "au au2"))):
        o.append(f"<circle class='{cls}' cx={cx} cy={cy} r={r} fill='url(#g-{k})'/>")
    o.append("</g>")
    # ---- words
    x0 = 56
    o.append(f"<text class=eb x={x0} y=92>{escape(cfg['eyebrow'])}</text>")
    ts = min(96, int(620 / (0.6 * len(cfg["title"]))))
    o.append(f"<text class=t style='--ts:{ts}px' x={x0 - 4} y={92 + 18 + ts * 0.78:.0f} fill='url(#word)'>{escape(cfg['title'])}</text>")
    ty = 92 + 18 + ts * 0.78 + 44
    for k, line in enumerate(cfg["tagline_lines"]):
        o.append(f"<text class=tag x={x0} y={ty + 32 * k:.0f}>{escape(line)}</text>")
    if " ".join(cfg["tagline_lines"]) != cfg["tagline"]:
        errs.append("tagline_lines do not join to the tagline")
    # pills, wrapped inside the left column
    px, py = x0, ty + 32 * len(cfg["tagline_lines"]) + 22
    for p in cfg["pills"]:
        w = 8.6 * len(p["text"]) + 30
        if px + w > 640:
            px, py = x0, py + 42
        o.append(f"<g class=pl-{p['hue']}><rect x={px:.1f} y={py:.0f} width={w:.1f} height=32 rx=16 stroke-width=1.5/>"
                 f"<text class=p x={px + w / 2:.1f} y={py + 21:.0f} text-anchor=middle>{escape(p['text'])}</text></g>")
        px += w + 10
    # ---- the die, its tiles, and the modules packed by area
    die_w, die_h = site["die_um"]
    cols, rows = (int(v) for v in atlas["tiles"].split("x"))
    dx0, dw = 700, 444
    dh = dw * die_h / die_w
    if dh > 230:                                  # a tall die: fit the height instead
        dh = 230
        dw = dh * die_w / die_h
        dx0 = 1144 - dw
    dy0 = 70
    tall = dx0 > 700        # a tall die stands at the right; its words take the column to its left
    ix, iy, iw = (700, 92, dx0 - 24 - 700) if tall else (dx0, dy0 + dh + 20, 450)
    mods = tile_modules(atlas)
    total = sum(a for _, a, _ in mods)
    share = total / (die_w * die_h)
    if not 0 < share < 1:
        errs.append(f"cell area {total:.0f} µm² is not a share of the die {die_w} × {die_h} µm")
    o.append(f"<text class=k x={ix if tall else dx0} y={iy - 18 if tall else dy0 - 16}>{escape(cfg['die_caption'])}</text>")
    o.append(f"<rect x={dx0} y={dy0} width={dw:.1f} height={dh:.1f} rx=8 style='fill:var(--bg);fill-opacity:.55'/>")
    # pack into a rectangle of the die's shape whose area is the measured share
    s = share ** 0.5
    pw, ph = dw * s, dh * s
    px0, py0 = dx0 + (dw - pw) / 2, dy0 + (dh - ph) / 2
    cat_of = {m: c for m, _, c in mods}
    for k, (m, x, y, w, h) in enumerate(squarify([(m, a) for m, a, _ in mods], px0, py0, pw, ph)):
        o.append(f"<rect class='blk c-{cat_of[m]}' style='--d:{k}' x={x:.1f} y={y:.1f} width={w:.1f} height={h:.1f} rx=2>"
                 f"<title>{escape(m)}: {a_fmt(dict((mm, aa) for mm, aa, _ in mods)[m])} µm², {cat_of[m]}</title></rect>")
    for c in range(1, cols):
        x = dx0 + dw * c / cols
        o.append(f"<line class=tile x1={x:.1f} y1={dy0} x2={x:.1f} y2={dy0 + dh:.1f}/>")
    for r in range(1, rows):
        y = dy0 + dh * r / rows
        o.append(f"<line class=tile x1={dx0} y1={y:.1f} x2={dx0 + dw:.1f} y2={y:.1f}/>")
    o.append(f"<rect class=edge x={dx0} y={dy0} width={dw:.1f} height={dh:.1f} rx=8/>")
    facts = [f"{cols} × {rows} tiles", f"{die_w:g} × {die_h:g} µm", "packed by area, not placed"]
    if tall:
        for k, t in enumerate(facts):
            o.append(f"<text class=m x={ix} y={iy + 8 + 18 * k:.0f}>{t}</text>")
        ky = iy + 8 + 18 * len(facts) + 22
    else:
        o.append(f"<text class=m x={ix} y={iy:.0f}>{' · '.join(facts)}</text>")
        ky = iy + 26
    # colour key: the categories in this build, in the spectrum's order
    present = [k for k in spectrum.ORDER if k in set(cat_of.values())]
    kx = ix
    for k in present:
        w = 7.0 * len(k) + 26
        if kx + w > ix + iw:
            kx, ky = ix, ky + 22
        o.append(f"<rect class=c-{k} x={kx} y={ky - 10:.0f} width=12 height=12 rx=3/>"
                 f"<text class=k x={kx + 18} y={ky:.0f}>{k}</text>")
        kx += w + 8
    # ---- the recorded pulse
    steps = sch["steps"]
    rise = next(k for k, st in enumerate(steps) if st["pin"])
    if steps[rise]["now"] != sch["deadline"]:
        errs.append(f"the recorded pin rises at now {steps[rise]['now']}, not at the deadline {sch['deadline']}")
    wx0, wx1, ylo, yhi = 760, 1144, 404, 372
    n = len(steps)
    xs = [wx0 + (wx1 - wx0) * k / (n - 1) for k in range(n)]
    pts, prev = [], None
    for k, st in enumerate(steps):
        y = yhi if st["pin"] else ylo
        if prev is not None and y != prev:
            pts.append((xs[k], prev))
        pts.append((xs[k], y))
        prev = y
    path = "M" + " L".join(f"{x:.1f},{y}" for x, y in pts)
    xr = xs[rise]
    o.append(f"<text class=m x=700 y={ylo - 2}>TRIG0</text>")
    o.append(f"<path class=wave pathLength=1 d='{path}'/>")
    o.append(f"<line class=mark x1={xr:.1f} y1={yhi - 16} x2={xr:.1f} y2={ylo + 12}/>")
    o.append(f"<text class=m x={xr + 7:.1f} y={yhi - 4}>recorded: high on tick {sch['deadline']:,}</text>")
    o.append(f"<circle class=dot r=5><animateMotion dur='4s' repeatCount='indefinite' path='{path}'/></circle>")
    # ---- defs: the glows and the word mark's gradient
    defs = ["<defs><clipPath id=clip><rect x=1 y=1 width={} height={} rx=21/></clipPath>".format(W - 2, H - 2)]
    for k in ("interface", "control", "timing", "memory"):
        defs.append(f"<radialGradient id=g-{k}><stop offset=0 class=s-{k}/><stop offset=1 class=s-{k} stop-opacity=0/></radialGradient>")
    defs.append("<linearGradient id=word x1=0 x2=1>" + "".join(
        f"<stop offset={i / (len(cfg['word_hues']) - 1):.2f} class=s-{k}/>" for i, k in enumerate(cfg["word_hues"])) + "</linearGradient></defs>")
    alt = cfg["alt"]
    svg = (f"<svg xmlns='http://www.w3.org/2000/svg' width='{W}' height='{H}' viewBox='0 0 {W} {H}' role='img'"
           f" aria-label='{escape(alt, quote=True)}'><title>{escape(alt)}</title><style>{style()}</style>"
           + "".join(defs) + "".join(o) + "</svg>\n")
    return xml(svg), errs


def a_fmt(v):
    return f"{v:,.1f}"


def xml(svg):
    """Quote every attribute, so the file is XML (GitHub serves it as an image), as cards.py does."""
    return re.sub(r"<[^<>]+>", lambda t: re.sub(r"(\s[\w:-]+)=([^\s'\">/]+)", r'\1="\2"', t.group(0)), svg)


def inputs():
    return (load("docs/hero.json"), load("docs/site/data/atlas.json"), load("docs/site/site.json"),
            load("docs/site/data/schematic.json"), (ROOT / "README.md").read_text())


def build_from(cfg, atlas, site, sch, readme):
    svg, errs = render(cfg, atlas, site, sch)
    return svg, errs + cite_errors(cfg, readme) + (
        [] if "docs/images/hero.svg" in readme else ["README.md does not show docs/images/hero.svg"])


def check_from(cfg, atlas, site, sch, readme, on_disk):
    svg, errs = build_from(cfg, atlas, site, sch, readme)
    if svg != on_disk:
        errs.append("docs/images/hero.svg is stale or hand-edited: run python3 docs/tools/hero.py")
    return errs


def main():
    cfg, atlas, site, sch, readme = inputs()
    if "--check" in sys.argv:
        errs = check_from(cfg, atlas, site, sch, readme, OUT.read_text() if OUT.exists() else "")
        for e in errs:
            print("hero:", e)
        if errs:
            sys.exit(1)
        print(f"hero: banner up to date; {len(tile_modules(atlas))} modules packed by measured area; cites hold")
        return
    if "--mutants" in sys.argv:
        good = OUT.read_text()
        muts = []

        def m(name, f):
            c, a, s, h, r = (copy.deepcopy(x) for x in (cfg, atlas, site, sch, readme))
            out = f(c, a, s, h, r)
            muts.append((name, check_from(*(out if isinstance(out, tuple) else (c, a, s, h, r)), good)))
        m("a pill gains an uncited number", lambda c, a, s, h, r: c["pills"].append({"text": "99 MHz", "hue": "timing"}))
        m("a cite drops out of the README", lambda c, a, s, h, r: (c, a, s, h, r.replace(c["cite"][0], "")))
        m("one module's measured area changes", lambda c, a, s, h, r: a["area"]["modules_um2"].update(
            {tile_modules(a)[0][0]: tile_modules(a)[0][1] + 500}))
        m("a module changes category", lambda c, a, s, h, r: [b.update(category="control") for b in a["blocks"]
                                                               if b["module"] == tile_modules(a)[0][0]])
        m("the die grows", lambda c, a, s, h, r: s.update(die_um=[s["die_um"][0] * 2, s["die_um"][1]]))
        m("the recorded pin rises a clock late", lambda c, a, s, h, r: h.update(deadline=h["deadline"] - 1))
        m("the README stops showing the banner", lambda c, a, s, h, r: (c, a, s, h, r.replace("docs/images/hero.svg", "x.svg")))
        m("a pill has a hue outside the spectrum", lambda c, a, s, h, r: c["pills"][0].update(hue="beige"))
        caught = 0
        for name, errs in muts:
            ok = bool(errs)
            caught += ok
            print(f"  {'caught' if ok else 'MISSED'}  {name}" + (f"  ({errs[0]})" if errs else ""))
        print(f"hero: --check caught {caught} of {len(muts)} broken copies")
        sys.exit(0 if caught == len(muts) else 1)
    svg, errs = render(cfg, atlas, site, sch)
    errs += cite_errors(cfg, readme)
    for e in errs:
        print("hero:", e)
    if errs:
        sys.exit(1)
    OUT.write_text(svg)
    print(f"hero: wrote {OUT.relative_to(ROOT)} ({len(svg) // 1024} KB)")


if __name__ == "__main__":
    main()
