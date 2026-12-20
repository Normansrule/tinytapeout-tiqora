#!/usr/bin/env python3
"""review.py — the design-review deck: tape-out, bring-up and FPGA, as slides.

    python3 docs/tools/review.py            write docs/site/review.html
    python3 docs/tools/review.py --check    fail if review.html is stale or any
                                            slide breaks a rule (make docs)
    python3 docs/tools/review.py --mutants  break a source or a slide in a scratch
                                            copy of the repository; --check must fail

Shared unchanged by tiqora-skywater130 and tinytapeout-tiqora. The slides follow
the shape of a university tape-out and bring-up course's design reviews: why the
chip exists, its features and pin-out, where its area goes (a hierarchy drill-down,
biggest block first), its timing, the tape-out flow step by step, the physical
design, what happens after tape-out, the FPGA flow, the bring-up plan rung by
rung, the bench, the status board and the open risks.

Nothing on a slide is typed twice. docs/review.json says which slides to show and
holds the prose; every number comes from the file that owns it:

    info.yaml                   title, clock, tiles, top module, every pin
    docs/progress.json          tape-out and FPGA flow states, with their evidence
    docs/datasheet.json         feature and performance claims, with their evidence
    docs/site/data/atlas.json   area per module (the hierarchy drill-down)
    docs/site/site.json         die size
    the ladder's source file    bring-up rungs and their likely-cause hints
    docs/images/*               diagrams other generators draw (inlined)

Every item on a slide is one of:
    {"progress": "Milestone / step"}       a step of docs/progress.json, with its evidence
    {"datasheet": "Section / text prefix"} a claim of docs/datasheet.json, with its evidence
    {"text", "label", ...}                 a claim, under datasheet.py's rules: measured
                                           (version, command, verify), design (verify)
                                           or estimate (basis)
    {"text"}                               plain prose: allowed only with no digit in it,
                                           so a number can never appear without evidence

Slides may carry speaker notes ("say", plain prose under the same no-number rule) and the
deck a talk length ("minutes"): S opens a speaker view with this slide, the next one, the
notes, a talk clock, a slide clock and the pace; a second copy of the page follows along.
A slide of type "matrix" draws docs/vplan.json through vplan.py (the verification plan).

The page is self-contained (fonts and images inlined), keyboard-operable (arrows,
Page Up/Down, Home/End, O for the overview, T for the theme, P to print, S to present), honours
reduced motion, and without JavaScript shows every slide one under the other.
Printing gives one slide per page: a PDF of the deck is one Print away.
"""
import base64, copy, html, json, math, os, re, shutil, subprocess, sys, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import datasheet            # noqa: E402  (claim rules, info.yaml parser)
import spectrum             # noqa: E402  (the colour system)
import vplan                # noqa: E402  (the verification plan, docs/vplan.json)

OUT = "docs/site/review.html"
CFG = "docs/review.json"
FONTS = {
    "head": "docs/site/lib/fonts/barlow-semi-condensed-latin-600-normal.woff2",
    "body": "docs/site/lib/fonts/atkinson-hyperlegible-next-latin-wght-normal.woff2",
    "mono": "docs/site/lib/fonts/atkinson-hyperlegible-mono-latin-wght-normal.woff2",
}
TYPES = ("cover", "chain", "points", "pins", "figure", "area", "flow", "ladder",
         "table", "status", "risks", "closing", "matrix")
STATE_WORDS = {"done": "done", "doing": "in progress", "todo": "not yet", "blocked": "blocked"}


def read(root, path):
    with open(os.path.join(root, path), encoding="utf-8") as f:
        return f.read()


def esc(s):
    return html.escape(str(s), quote=True)


def md(s):
    """`code` and **bold** in slide prose; everything else escaped."""
    out = esc(s)
    out = re.sub(r"`([^`]+)`", r"<code>\1</code>", out)
    return re.sub(r"\*\*([^*]+)\*\*", r"<b>\1</b>", out)


def fnum(v, nd=0):
    return f"{v:,.{nd}f}"


# ---------------------------------------------------------------- sources

class Sources:
    def __init__(self, root):
        self.root = root
        self.cfg = json.loads(read(root, CFG))
        self.proj, self.pins = datasheet.info_yaml(root)
        self.progress = json.loads(read(root, "docs/progress.json"))
        self.ds = json.loads(read(root, "docs/datasheet.json"))
        self.atlas = json.loads(read(root, "docs/site/data/atlas.json"))
        self.site = json.loads(read(root, "docs/site/site.json"))
        self.problems = []

    # a step of progress.json, by "Milestone / step"
    def step(self, ref):
        ms, _, st = ref.partition(" / ")
        for m in self.progress["milestones"]:
            if m["name"] == ms:
                for s in m["steps"]:
                    if s["step"] == st:
                        return s
        self.problems.append(f"progress step not found: {ref!r}")
        return None

    # a claim of datasheet.json, by "Section / text prefix"
    def claim(self, ref):
        sect, _, prefix = ref.partition(" / ")
        hits = [c for s in self.ds["sections"] if s["title"] == sect
                for c in s["claims"] if c.get("text", "").startswith(prefix)]
        if len(hits) != 1:
            self.problems.append(f"datasheet claim {ref!r}: {len(hits)} matches, need exactly 1")
            return None
        return hits[0]


def evidence_of(src, item):
    """(text, evidence dict) for one slide item; evidence None for plain prose."""
    if "progress" in item:
        s = src.step(item["progress"])
        if s is None:
            return item.get("text", item["progress"]), {"label": "missing", "detail": ""}
        text = item.get("text") or s["step"]
        if s["state"] in ("done", "doing"):
            e = s["evidence"]
            return text, {"label": "measured", "version": e["version"], "command": e["command"],
                          "result": e.get("result", ""), "state": s["state"]}
        return text, {"label": "todo", "detail": s.get("next", ""), "state": s["state"]}
    if "datasheet" in item:
        c = src.claim(item["datasheet"])
        if c is None:
            return item.get("text", item["datasheet"]), {"label": "missing", "detail": ""}
        return item.get("text") or c["text"], claim_evidence(c)
    if "label" in item:
        return item.get("text", ""), claim_evidence(item)
    return item.get("text", ""), None


def claim_evidence(c):
    if c["label"] == "measured":
        return {"label": "measured", "version": c.get("version", ""), "command": c.get("command", "")}
    if c["label"] == "design":
        return {"label": "design", "files": sorted({v["file"] for v in c.get("verify", [])})}
    return {"label": "estimate", "basis": c.get("basis", "")}


def ev_html(ev, long=False, short=False):
    if ev is None:
        return ""
    lab = ev["label"]
    if lab == "todo" and short:
        # a flow step that is not done says so in its own state line; the open steps
        # and what each waits for are on the risks slide
        return ""
    if lab == "measured" and short:
        # a cover card names the run; the command is one hover (or the status slide) away
        return (f'<span class="ev" data-hue="memory" title="{esc(ev["command"])}"><i class="ev-dot"></i>'
                f'<b>measured</b><span class="ev-d">{esc(ev["version"].split(" · ")[0])}</span></span>')
    if lab == "measured":
        word, hue = "measured", "memory"
        det = f"{ev['version']} · <code>{esc(ev['command'])}</code>"
        if long and ev.get("result"):
            det = f"{esc(ev['result'])} — " + det
    elif lab == "design":
        word, hue = "by design", "interface"
        det = ", ".join(f"<code>{esc(f)}</code>" for f in ev["files"])
    elif lab == "estimate":
        word, hue = "estimate", "timing"
        det = esc(ev["basis"])
    elif lab == "todo":
        word, hue = "not yet", "control"
        det = esc(ev.get("detail", ""))
    else:
        word, hue, det = "missing", "control", ""
    return (f'<span class="ev" data-hue="{hue}"><i class="ev-dot"></i><b>{word}</b>'
            f'<span class="ev-d">{det}</span></span>')


# ---------------------------------------------------------------- area

def area_tree(atlas):
    """Hierarchical area per block path: own area (atlas modules_um2) plus children's."""
    own = atlas["area"]["modules_um2"]
    blocks = {b["path"]: b for b in atlas["blocks"] if "tile" in b.get("builds", ["tile"])}
    memo = {}

    def hier(path):
        if path not in memo:
            b = blocks[path]
            memo[path] = own.get(b["module"], 0.0) + sum(hier(c) for c in b.get("children", []) if c in blocks)
        return memo[path]

    root = next(p for p in blocks if "/" not in p)
    return blocks, hier, root


def ff_of(blocks, path):
    b = blocks[path]
    return b.get("ff_bits", 0) + sum(ff_of(blocks, c) for c in b.get("children", []) if c in blocks)


# ---------------------------------------------------------------- slides

def slide_cover(src, s):
    p = src.proj
    stats = []
    for it in s.get("stats", []):
        text, ev = evidence_of(src, it)
        stats.append(f'<div class="stat" data-hue="{esc(it.get("hue", "evidence"))}"><b>{esc(it["big"])}</b>'
                     f'<span>{md(text)}</span>{ev_html(ev, short=True)}</div>')
    img = ""
    if s.get("image"):
        img = (f'<img class="cover-img" alt="{esc(s.get("image_alt", ""))}" '
               f'src="{data_uri(src.root, s["image"])}">')
    return f"""{img}<div class="cover-shade"></div>
<div class="cover-body">
<p class="kicker">{md(s.get("kicker", ""))}</p>
<h1 class="cover-title">{esc(src.cfg["chip"])}</h1>
<p class="cover-sub">{md(s.get("headline", ""))}</p>
<p class="cover-meta"><code>{esc(p.get("top_module", ""))}</code> · {esc(p.get("tiles", ""))} Tiny Tapeout tiles ·
{fnum(int(p.get("clock_hz", "0")) / 1e6)} MHz clock target · SkyWater sky130</p>
<div class="stats">{"".join(stats)}</div>
</div>"""


def slide_chain(src, s):
    cols = []
    for i, c in enumerate(s["links"]):
        text, ev = evidence_of(src, c)
        cols.append(f'<div class="link" data-hue="{esc(c.get("hue", spectrum.ORDER[i % 7]))}">'
                    f'<span class="link-n">{i + 1}</span><h3>{esc(c["head"])}</h3><p>{md(text)}</p>{ev_html(ev)}</div>')
    return f'<div class="chain">{"<i class=arrow></i>".join(cols)}</div>' + foot_note(s)


def slide_points(src, s):
    items = []
    for it in s["items"]:
        text, ev = evidence_of(src, it)
        head = f'<h3>{esc(it["head"])}</h3>' if it.get("head") else ""
        items.append(f'<li data-hue="{esc(it.get("hue", "evidence"))}">{head}<p>{md(text)}</p>{ev_html(ev)}</li>')
    cls = "points cols" + str(s.get("columns", 2)) + (" dense" if len(s.get("items", [])) > 6 else "")
    return f'<ul class="{cls}">{"".join(items)}</ul>' + foot_note(s)


def slide_pins(src, s):
    groups = [("ui", "inputs", "ui_in"), ("uo", "outputs", "uo_out"), ("uio", "bidirectional", "uio")]
    hues = s.get("hues", {})
    cols = []
    for pre, word, bus in groups:
        rows = []
        for i in range(8):
            k = f"{pre}[{i}]"
            v = src.pins.get(k, "")
            hue = next((h for pat, h in hues.items() if re.search(pat, v)), "pins")
            parts = [x.strip() for x in v.split(" / ")]
            first, rest = parts[0], " · ".join(parts[1:])
            rows.append(f'<tr data-hue="{esc(hue)}"><th><code>{esc(bus)}[{i}]</code></th>'
                        f'<td><b>{esc(first)}</b>{"<span>" + esc(rest) + "</span>" if rest else ""}</td></tr>')
        cols.append(f'<table class="pins"><caption>{esc(word)}</caption>{"".join(rows)}</table>')
    return f'<div class="pin-cols">{"".join(cols)}</div>' + foot_note(s, default="From the pinout in <code>info.yaml</code>, the file Tiny Tapeout builds from.")


def slide_figure(src, s):
    side = ""
    if s.get("items"):
        lis = []
        for it in s["items"]:
            text, ev = evidence_of(src, it)
            lis.append(f'<li data-hue="{esc(it.get("hue", "evidence"))}"><p>{md(text)}</p>{ev_html(ev)}</li>')
        side = f'<ul class="side">{"".join(lis)}</ul>'
    cls = "figure with-side" if side else "figure"
    return (f'<div class="{cls}"><figure><img alt="{esc(s["alt"])}" src="{data_uri(src.root, s["image"])}">'
            f'<figcaption>{md(s.get("caption", ""))}</figcaption></figure>{side}</div>')


def slide_area(src, s):
    blocks, hier, root = area_tree(src.atlas)
    total = hier(root)
    die = src.site["die_um"][0] * src.site["die_um"][1]
    # the level worth showing: walk down while a block has a single child
    top = root
    while len([c for c in blocks[top].get("children", []) if c in blocks]) == 1:
        top = [c for c in blocks[top]["children"] if c in blocks][0]
    kids = sorted([c for c in blocks[top].get("children", []) if c in blocks], key=hier, reverse=True)
    own_top = total - sum(hier(c) for c in kids)
    a = src.atlas["area"]
    cmd = a["command"]
    bars = []
    for c in kids:
        b = blocks[c]
        pct = 100 * hier(c) / total
        bars.append(f'<div class="bar" data-hue="{esc(b.get("category", "control"))}" style="--w:{100 * hier(c) / hier(kids[0]):.2f}%">'
                    f'<span class="bar-name">{esc(b.get("title", b["module"]))} <code>{esc(b["module"])}</code></span>'
                    f'<span class="bar-fill"></span><span class="bar-val">{fnum(hier(c))} µm² · {pct:.1f}%</span></div>')
    big = kids[0]
    sub = sorted([c for c in blocks[big].get("children", []) if c in blocks], key=hier, reverse=True)
    drill = ""
    if sub:
        own_big = hier(big) - sum(hier(c) for c in sub)
        rows = "".join(f'<li data-hue="{esc(blocks[c].get("category", "control"))}"><span>{esc(blocks[c].get("title", blocks[c]["module"]))}</span>'
                       f'<b>{fnum(hier(c))} µm²</b><em>{100 * hier(c) / hier(big):.0f}% of it</em></li>' for c in sub)
        rows += (f'<li data-hue="{esc(blocks[big].get("category", "control"))}"><span>its own logic</span><b>{fnum(own_big)} µm²</b>'
                 f'<em>{100 * own_big / hier(big):.0f}% of it</em></li>')
        drill = (f'<div class="drill"><h3>Inside the biggest: {esc(blocks[big].get("title", blocks[big]["module"]))}</h3>'
                 f'<ul>{rows}</ul></div>')
    ffs = ff_of(blocks, root)
    return f"""<div class="area">
<div class="area-total">
<p class="big-num">{fnum(total)}<small> µm²</small></p>
<p>summed standard-cell area of <code>{esc(src.atlas["top"])}</code>, before placement</p>
<p class="big-num sm">{100 * total / die:.0f}<small>% of the {esc(src.proj.get("tiles", ""))} die</small></p>
<p>{fnum(die)} µm² die ({src.site["die_um"][0]} × {src.site["die_um"][1]} µm)</p>
<p class="big-num sm">{fnum(ffs)}<small> flip-flop bits</small></p>
<p>own logic of the top levels: {fnum(own_top)} µm²</p>
{ev_html({"label": "measured", "version": "atlas " + a["library"], "command": cmd})}
</div>
<div class="area-bars"><h3>Where it goes, biggest first <span>(each block with everything inside it)</span></h3>{"".join(bars)}{drill}</div>
</div>""" + foot_note(s)


def slide_flow(src, s):
    nodes = []
    for i, st in enumerate(s["stages"]):
        if "progress" in st:
            text, ev = evidence_of(src, st)
            state = ev.get("state", "todo") if ev else "todo"
        else:
            text, ev = evidence_of(src, st)
            state = st.get("state", "process")
        sub = f'<p class="node-sub">{md(st["sub"])}</p>' if st.get("sub") else ""
        nodes.append(f'<li class="node st-{state}" data-hue="{esc(st.get("hue", "evidence"))}" style="--i:{i}">'
                     f'<span class="node-mark" aria-hidden="true"></span>'
                     f'<h3><span class="node-n">{i + 1}</span>{esc(st["name"])}</h3>{sub}'
                     f'<p class="node-state">{esc(STATE_WORDS.get(state, "process step"))}</p>'
                     f'<p class="node-what">{md(text)}</p>{ev_html(ev, short=True)}</li>')
    done = sum(1 for n in s["stages"] if "progress" in n and (src.step(n["progress"]) or {}).get("state") == "done")
    tracked = sum(1 for n in s["stages"] if "progress" in n)
    extra = ""
    if s.get("notes"):
        lis = []
        for it in s["notes"]:
            text, ev = evidence_of(src, it)
            head = f'<b>{esc(it["head"])}</b> ' if it.get("head") else ""
            lis.append(f'<li data-hue="{esc(it.get("hue", "evidence"))}"><p>{head}{md(text)}</p>{ev_html(ev, short=True)}</li>')
        extra = f'<ul class="flow-notes">{"".join(lis)}</ul>'
    cols = s.get("columns", len(s["stages"]))
    return (f'<p class="flow-count"><b>{done}</b> of {tracked} tracked steps done</p>'
            f'<ol class="flow" style="--cols:{cols}">{"".join(nodes)}</ol>{extra}' + foot_note(s))


def ladder_source(root, spec):
    """The rung names (and hints, if any) from the ladder's source file."""
    txt = read(root, spec["file"])
    m = re.search(spec["rungs"], txt, re.S)
    if not m:
        raise ValueError(f"{spec['file']}: /{spec['rungs']}/ not found")
    return re.findall(r'"(\w+)"', m.group(1))


def slide_ladder(src, s):
    names = ladder_source(src.root, s["source"])
    by = {r["rung"]: r for r in s["rungs"]}
    if [r["rung"] for r in s["rungs"]] != names:
        src.problems.append(f"ladder rungs {[r['rung'] for r in s['rungs']]} differ from {s['source']['file']}: {names}")
    rows = []
    for i, n in enumerate(names):
        r = by.get(n, {"rung": n, "observe": "?", "pass": "?"})
        rows.append(f'<li data-hue="{esc(r.get("hue", "evidence"))}" style="--i:{i}"><span class="rung-n">{i + 1}</span>'
                    f'<h3>{esc(n)}</h3><p class="obs">{md(r["observe"])}</p><p class="pass">{md(r["pass"])}</p></li>')
    proof = []
    for it in s.get("proof", []):
        text, ev = evidence_of(src, it)
        proof.append(f'<li><p>{md(text)}</p>{ev_html(ev, long=True)}</li>')
    run = "".join(f"<code>{esc(c)}</code>" for c in s.get("run", []))
    return (f'<div class="ladder"><ol class="rungs{" tight" if len(names) > 6 else ""}" reversed>{"".join(reversed(rows))}</ol>'
            f'<div class="ladder-side"><h3>Run it</h3><div class="run">{run}</div>'
            f'<h3>Checked before any chip exists</h3><ul class="proof">{"".join(proof)}</ul></div></div>' + foot_note(s))


def slide_table(src, s):
    head = "".join(f"<th>{esc(h)}</th>" for h in s["head"]) + "<th>evidence</th>"
    rows = []
    for r in s["rows"]:
        text, ev = evidence_of(src, r)
        cells = "".join(f"<td>{md(c)}</td>" for c in r["cells"])
        rows.append(f'<tr data-hue="{esc(r.get("hue", "evidence"))}">{cells}<td>{ev_html(ev)}</td></tr>')
    return f'<table class="grid"><thead><tr>{head}</tr></thead><tbody>{"".join(rows)}</tbody></table>' + foot_note(s)


def slide_status(src, s):
    cols, done, total = [], 0, 0
    for m in src.progress["milestones"]:
        lis = []
        for st in m["steps"]:
            total += 1
            done += st["state"] == "done"
            lis.append(f'<li class="st-{st["state"]}"><i aria-hidden="true"></i>'
                       f'<span>{esc(st["step"])}</span><em>{esc(STATE_WORDS[st["state"]])}</em></li>')
        n = sum(1 for st in m["steps"] if st["state"] == "done")
        cols.append(f'<div class="ms"><h3>{esc(m["name"])} <span>{n}/{len(m["steps"])}</span></h3><ul>{"".join(lis)}</ul></div>')
    return (f'<p class="flow-count"><b>{done}</b> of {total} steps done, each with the version and command that '
            f'measured it in <code>docs/progress.json</code></p><div class="board">{"".join(cols)}</div>' + foot_note(s))


def slide_risks(src, s):
    rows = []
    for r in s["risks"]:
        text, ev = evidence_of(src, r)
        rows.append(f'<tr data-hue="{esc(r.get("hue", "control"))}"><th>{md(r["risk"])}</th><td>{md(text)}</td>'
                    f'<td>{ev_html(ev)}</td></tr>')
    todo = [(m["name"], st) for m in src.progress["milestones"] for st in m["steps"] if st["state"] != "done"]
    nxt = "".join(f'<li><b>{esc(st["step"])}</b> <span>({esc(mn)})</span>: {esc(st.get("next", ""))}</li>' for mn, st in todo)
    return (f'<div class="risks"><table class="grid"><thead><tr><th>risk</th><th>what is done about it</th>'
            f'<th>evidence</th></tr></thead><tbody>{"".join(rows)}</tbody></table>'
            f'<div class="next"><h3>Open steps, from <code>docs/progress.json</code></h3><ul>{nxt}</ul></div></div>' + foot_note(s))


def slide_closing(src, s):
    cmds = "".join(f'<li><code>{esc(c["cmd"])}</code><span>{md(c["what"])}</span></li>' for c in s["commands"])
    return (f'<div class="closing"><p class="closing-line">{md(s.get("line", ""))}</p><ul class="cmds">{cmds}</ul>'
            f'<p class="closing-foot">{md(s.get("foot", ""))}</p></div>')


def chip(i):
    """A check's name, short: a cocotb test loses its prefixes and gets an outline (the full name is its title)."""
    short = re.sub(r"^(?:cocotb:)?test_", "", i)
    return f'<code class="cc" title="{esc(i)}">{esc(short)}</code>' if short != i else f"<code>{esc(i)}</code>"


def slide_matrix(src, s):
    """docs/vplan.json as a feature-by-method grid; every name and count comes from vplan.Plan."""
    plan = vplan.Plan(src.root)
    src.problems += [f"vplan: {p}" for p in plan.problems]
    mx = plan.matrix()
    head = "<th>feature</th>" + "".join(f'<th title="{esc(m["how"])}">{esc(m["name"])}</th>' for m in mx["methods"])
    names = {m["key"]: m["name"] for m in mx["methods"]}
    rows = []
    for r in mx["rows"]:
        tds = []
        for c in r["cells"]:
            if c["ids"]:
                chips = "".join(chip(i) for i in c["ids"])
                mut = f'<span class="mut" title="deliberate breaks these checks catch">{c["mutants"]}&times;</span>' if c["mutants"] else ""
                tds.append(f'<td class="cov" data-m="{esc(names[c["method"]])}">{chips}{mut}</td>')
            elif c["na"]:
                tds.append(f'<td class="na" data-m="{esc(names[c["method"]])}" title="{esc(c["na"])}"><span>n/a</span><small>{esc(c["na"])}</small></td>')
            else:
                tds.append(f'<td class="gap" data-m="{esc(names[c["method"]])}" title="{esc(c["gap"])}"><span>gap</span><small>{esc(c["gap"])}</small></td>')
        rows.append(f'<tr data-hue="{esc(r["hue"])}"><th title="{esc(r["what"])}">{esc(r["name"])}</th>{"".join(tds)}</tr>')
    return (f'<p class="flow-count mx-count"><b>{mx["covered"]}</b> of {mx["cells"]} feature-by-method cells covered, '
            f'<b class="gapn">{mx["gaps"]}</b> named gaps, '
            + (f'{mx["na"]} not applicable, ' if mx["na"] else "") +
            f'<b class="mutn">{mx["mutants"]}</b> deliberate breaks '
            f'that must fail a check; outlined names are cocotb tests (<code>docs/VPLAN.md</code>)</p>'
            f'<table class="matrix{" roomy" if len(mx["rows"]) <= 6 else ""}"><thead><tr>{head}</tr></thead><tbody>{"".join(rows)}</tbody></table>' + foot_note(s))


def foot_note(s, default=""):
    t = md(s["note"]) if s.get("note") else default
    return f'<p class="note">{t}</p>' if t else ""


RENDER = {"cover": slide_cover, "chain": slide_chain, "points": slide_points, "pins": slide_pins,
          "figure": slide_figure, "area": slide_area, "flow": slide_flow, "ladder": slide_ladder,
          "table": slide_table, "status": slide_status, "risks": slide_risks, "closing": slide_closing,
          "matrix": slide_matrix}


# ---------------------------------------------------------------- page

def data_uri(root, path):
    raw = open(os.path.join(root, path), "rb").read()
    mime = {"svg": "image/svg+xml", "jpg": "image/jpeg", "png": "image/png", "webp": "image/webp",
            "woff2": "font/woff2"}[path.rsplit(".", 1)[1]]
    return f"data:{mime};base64," + base64.b64encode(raw).decode()


def hue_css():
    light = ";".join(f"--{k}:{v['ink']};--{k}-f:{v['fill']};--{k}-w:{v['wash']}" for k, v in spectrum.HUES.items())
    dark = ";".join(f"--{k}:{v['ink_d']};--{k}-f:{v['fill_d']};--{k}-w:{v['wash_d']}" for k, v in spectrum.HUES.items())
    sel = "".join(f"[data-hue={k}]{{--h:var(--{k});--hf:var(--{k}-f);--hw:var(--{k}-w)}}" for k in spectrum.HUES)
    return light, dark, sel


CSS = r"""
@font-face{font-family:Head;src:url(%(head)s) format("woff2");font-weight:600}
@font-face{font-family:Body;src:url(%(body)s) format("woff2");font-weight:200 800}
@font-face{font-family:Mono;src:url(%(mono)s) format("woff2");font-weight:200 800}
:root{%(light)s;--bg:#e9e7e0;--paper:#f7f6f1;--ink:#16181d;--dim:#545a66;--line:#d5d2c8;--card:#ffffff;color-scheme:light}
:root[data-theme=dark]{%(dark)s;--bg:#05070b;--paper:#0d1117;--ink:#eef1f6;--dim:#a3abb9;--line:#262d3a;--card:#141a24;color-scheme:dark}
@media (prefers-color-scheme:dark){:root:not([data-theme=light]){%(dark)s;--bg:#05070b;--paper:#0d1117;--ink:#eef1f6;--dim:#a3abb9;--line:#262d3a;--card:#141a24;color-scheme:dark}}
%(sel)s
*{box-sizing:border-box}
html,body{margin:0;background:var(--bg);color:var(--ink);font-family:Body,system-ui,sans-serif}
code{font-family:Mono,ui-monospace,monospace;font-size:.92em}
.skip{position:absolute;left:-999px}.skip:focus{left:1rem;top:1rem;z-index:9;background:var(--card);padding:.5rem}
.slide{--u:1cqw;position:relative;width:min(100%%,1600px);margin:0 auto 2.2rem;aspect-ratio:16/9;container-type:inline-size;
  background:var(--paper);border-radius:1.2cqw;overflow:hidden;box-shadow:0 .6cqw 2.4cqw rgba(0,0,0,.18)}
.inner{position:absolute;inset:0;padding:3.6cqw 4.4cqw 4.4cqw;display:flex;flex-direction:column;font-size:1.32cqw;line-height:1.38}
.slide::before{content:"";position:absolute;left:0;right:0;top:0;height:.42cqw;
  background:linear-gradient(90deg,var(--interface-f),var(--compute-f),var(--memory-f),var(--timing-f),var(--control-f),var(--pins-f),var(--evidence-f))}
.slide::after{content:"";position:absolute;inset:0;pointer-events:none;opacity:.5;
  background-image:linear-gradient(var(--line) 1px,transparent 1px),linear-gradient(90deg,var(--line) 1px,transparent 1px);
  background-size:4cqw 4cqw;mask-image:radial-gradient(ellipse at 100%% 0%%,#000 0,transparent 45%%)}
.eyebrow{margin:0;font:700 1.05cqw/1 Mono,monospace;letter-spacing:.12em;text-transform:uppercase;color:var(--h,var(--dim))}
h2{font:600 3.5cqw/1.04 Head,sans-serif;margin:.55cqw 0 .3cqw;letter-spacing:-.01em}
.lede{margin:.2cqw 0 1.4cqw;color:var(--dim);font-size:1.45cqw;max-width:78%%}
h3{font:600 1.6cqw/1.1 Head,sans-serif;margin:0 0 .4cqw}
.folio{position:absolute;left:4.4cqw;right:4.4cqw;bottom:1.5cqw;display:flex;justify-content:space-between;
  font:500 .95cqw/1 Mono,monospace;color:var(--dim);z-index:2}
.note{margin-top:auto;padding-top:.8cqw;color:var(--dim);font-size:1.05cqw}
.ev{display:inline-flex;align-items:baseline;gap:.45cqw;margin-top:.35cqw;font-size:.92cqw;line-height:1.3;color:var(--dim)}
.ev b{color:var(--h);font:700 .86cqw/1 Mono,monospace;text-transform:uppercase;letter-spacing:.06em;white-space:nowrap}
.ev-dot{width:.62cqw;height:.62cqw;border-radius:50%%;background:var(--hf);flex:none;align-self:center}
.ev-d code{font-size:.95em}
/* cover */
.cover-img{position:absolute;inset:0;width:100%%;height:100%%;object-fit:cover;opacity:.55;filter:saturate(1.2)}
.cover-shade{position:absolute;inset:0;background:linear-gradient(100deg,var(--paper) 30%%,color-mix(in srgb,var(--paper) 55%%,transparent) 62%%,transparent)}
.cover-body{position:relative;display:flex;flex-direction:column;height:100%%}
.kicker{font:700 1.2cqw/1 Mono,monospace;letter-spacing:.16em;text-transform:uppercase;color:var(--evidence);margin:0}
.cover-title{font:600 12cqw/.92 Head,sans-serif;margin:1.2cqw 0 0;letter-spacing:-.02em;
  background:linear-gradient(90deg,var(--evidence-f),var(--control-f),var(--compute-f));-webkit-background-clip:text;background-clip:text;color:transparent}
.cover-sub{font:600 3cqw/1.3 Head,sans-serif;margin:.4cqw 0 0;max-width:62%%}
.cover-meta{color:var(--dim);font-size:1.3cqw;margin:1cqw 0 0}
.stats{display:grid;grid-template-columns:repeat(4,1fr);gap:1.2cqw;margin-top:auto;max-width:86%%}
.stat{background:color-mix(in srgb,var(--card) 88%%,transparent);border:1px solid var(--line);border-top:.35cqw solid var(--hf);border-radius:.8cqw;padding:1cqw 1.2cqw;display:flex;flex-direction:column}
.stat>b{font:600 3cqw/1 Head,sans-serif;color:var(--h)}.stat>span{font-size:1.05cqw;margin:.3cqw 0 .2cqw}.stat{min-width:0}.stat .ev{margin-top:auto}
/* chain */
.chain{display:flex;align-items:stretch;gap:0;flex:1;max-height:62%%}
.link{flex:1;background:var(--card);border:1px solid var(--line);border-radius:1cqw;padding:1.4cqw;position:relative;border-top:.45cqw solid var(--hf)}
.link-n{font:600 4cqw/1 Head,sans-serif;color:var(--hf);opacity:.35;position:absolute;right:1.2cqw;top:.8cqw}
.link h3{color:var(--h);font-size:2cqw}
.link p{margin:.4cqw 0}
.arrow{flex:0 0 2.4cqw;align-self:center;height:2.4cqw;background:var(--dim);clip-path:polygon(0 30%%,55%% 30%%,55%% 0,100%% 50%%,55%% 100%%,55%% 70%%,0 70%%);opacity:.5;margin:0 .4cqw}
/* points */
.points{list-style:none;margin:0;padding:0;display:grid;gap:1.1cqw 1.6cqw}
.points.cols2{grid-template-columns:1fr 1fr}.points.cols3{grid-template-columns:1fr 1fr 1fr}
.points li{background:var(--card);border:1px solid var(--line);border-left:.45cqw solid var(--hf);border-radius:.8cqw;padding:1cqw 1.3cqw}
.points li h3{color:var(--h)}.points li p{margin:0}
.points.dense{gap:.7cqw 1.4cqw}.points.dense li{padding:.6cqw 1.1cqw;font-size:1.16cqw;line-height:1.35}.points.dense h3{margin:0 0 .15cqw}
/* pins */
.pin-cols{display:grid;grid-template-columns:repeat(3,1fr);gap:1.4cqw}
table.pins{border-collapse:separate;border-spacing:0 .32cqw;width:100%%;font-size:1.06cqw}
table.pins caption{text-align:left;font:700 1cqw/1 Mono,monospace;letter-spacing:.12em;text-transform:uppercase;color:var(--dim);padding-bottom:.4cqw}
table.pins th{width:6.5cqw;text-align:left;font-weight:400;background:var(--hw);color:var(--h);border-radius:.5cqw 0 0 .5cqw;padding:.45cqw .6cqw;border-left:.35cqw solid var(--hf)}
table.pins td{background:var(--card);border-radius:0 .5cqw .5cqw 0;padding:.45cqw .7cqw;line-height:1.2}
table.pins td span{display:block;color:var(--dim);font-size:.92cqw}
/* figure */
.figure{flex:1;display:flex;gap:2cqw;min-height:0}.figure figure{margin:0;flex:1;display:flex;flex-direction:column;min-height:0}
.figure img{flex:1;min-height:0;width:100%%;object-fit:contain;border-radius:.8cqw;background:#0d1117}
.figure figcaption{color:var(--dim);font-size:1.02cqw;margin-top:.6cqw}
.figure.with-side figure{flex:1.75}.side{flex:1;list-style:none;margin:0;padding:0;display:flex;flex-direction:column;gap:.8cqw}
.side li{background:var(--card);border:1px solid var(--line);border-left:.45cqw solid var(--hf);border-radius:.7cqw;padding:.8cqw 1cqw}.side p{margin:0}
/* area */
.area{display:grid;grid-template-columns:30%% 1fr;gap:2.4cqw;flex:1;min-height:0}
.area-total p{margin:0 0 .5cqw;color:var(--dim)}
.big-num{font:600 5.6cqw/1 Head,sans-serif;color:var(--ink)!important;margin:0!important}
.big-num.sm{font-size:3.4cqw;margin-top:1.2cqw!important}.big-num small{font-size:.42em;color:var(--dim)}
.area-bars h3 span{font:400 1.05cqw Body,sans-serif;color:var(--dim)}
.bar{display:grid;grid-template-columns:22cqw 1fr 13cqw;align-items:center;gap:1cqw;margin:.4cqw 0;font-size:1.06cqw}
.bar-name code{color:var(--dim);font-size:.85em}
.bar-fill{height:1.45cqw;border-radius:.4cqw;background:linear-gradient(90deg,var(--hf),color-mix(in srgb,var(--hf) 55%%,transparent));width:var(--w);transform-origin:left;animation:grow .9s cubic-bezier(.2,.8,.2,1) both}
.bar-val{font-family:Mono,monospace;font-size:.95cqw;color:var(--dim)}
@keyframes grow{from{transform:scaleX(0)}}
.drill{margin-top:1.2cqw;border-top:1px dashed var(--line);padding-top:.9cqw}
.drill ul{list-style:none;padding:0;margin:0;display:grid;grid-template-columns:repeat(3,1fr);gap:.6cqw}
.drill li{background:var(--hw);border-radius:.6cqw;padding:.6cqw .8cqw;display:flex;flex-direction:column;font-size:1cqw}
.drill li b{font:600 1.7cqw/1.1 Head,sans-serif;color:var(--h)}.drill li em{color:var(--dim);font-style:normal}
/* flow */
.flow-count{margin:0 0 .9cqw;color:var(--dim)}.flow-count b{font:600 2.2cqw Head,sans-serif;color:var(--memory)}
.flow{list-style:none;margin:0;padding:0;display:grid;grid-template-columns:repeat(var(--cols),1fr);gap:.8cqw;position:relative}
.node{background:var(--card);border:1px solid var(--line);border-radius:.8cqw;padding:.9cqw .9cqw 1cqw;position:relative;font-size:1cqw;line-height:1.35}
.node h3{font-size:1.45cqw;display:flex;gap:.4cqw;align-items:baseline}.node-n{font:700 .9cqw Mono,monospace;color:var(--dim)}
.node-sub{margin:0 0 .3cqw;color:var(--dim)}.node-what{margin:.2cqw 0 0}
.node-state{margin:0;font:700 .86cqw/1 Mono,monospace;text-transform:uppercase;letter-spacing:.08em}
.node-mark{position:absolute;right:.8cqw;top:.8cqw;width:1.5cqw;height:1.5cqw;border-radius:50%%}
.st-done .node-mark{background:var(--memory-f);box-shadow:0 0 0 .35cqw color-mix(in srgb,var(--memory-f) 25%%,transparent)}
.st-done .node-state{color:var(--memory)}
.st-todo .node-mark,.st-blocked .node-mark{border:.22cqw dashed var(--control-f)}.st-todo .node-state{color:var(--control)}
.st-process .node-mark{border:.22cqw solid var(--dim)}.st-process .node-state{color:var(--dim)}
.st-todo{border-style:dashed}
.node::before{content:"";position:absolute;left:0;right:0;top:-1px;height:.3cqw;border-radius:.8cqw .8cqw 0 0;background:var(--hf);
  transform-origin:left;animation:grow .6s calc(var(--i) * 90ms) both}
.flow-notes{list-style:none;margin:1.1cqw 0 0;padding:0;display:grid;grid-template-columns:repeat(3,1fr);gap:.8cqw}
.flow-notes li{background:var(--hw);border-radius:.7cqw;padding:.6cqw .9cqw;font-size:.98cqw;line-height:1.35}.flow-notes p{margin:0}
/* ladder */
.ladder{display:grid;grid-template-columns:1.25fr 1fr;gap:2cqw;flex:1;min-height:0}
.rungs{list-style:none;margin:0;padding:0 0 0 2.6cqw;display:flex;flex-direction:column;gap:.35cqw;position:relative}
.rungs::before,.rungs::after{content:"";position:absolute;top:0;bottom:0;width:.4cqw;border-radius:.2cqw;background:var(--line)}
.rungs::before{left:.6cqw}.rungs::after{left:1.6cqw}
.rungs li{background:var(--card);border:1px solid var(--line);border-left:.45cqw solid var(--hf);border-radius:.7cqw;padding:.42cqw 1cqw;display:grid;
  grid-template-columns:2.4cqw 8cqw 1fr;column-gap:.8cqw;align-items:baseline;font-size:.92cqw;line-height:1.35;animation:rise .5s calc(var(--i) * 80ms) both}
@keyframes rise{from{opacity:0;transform:translateY(.8cqw)}}
.rung-n{font:600 2cqw/1 Head,sans-serif;color:var(--hf);grid-row:span 2}
.rungs.tight{gap:.25cqw}.rungs.tight li{padding:.25cqw .9cqw;line-height:1.22}.rungs.tight .rung-n{font-size:1.7cqw}
.rungs h3{grid-row:span 2;margin:0;color:var(--h)}.rungs .obs,.rungs .pass{margin:0}.rungs .pass{color:var(--dim)}
.ladder-side h3{margin-top:0}.run{display:flex;flex-direction:column;gap:.35cqw;margin-bottom:1.2cqw}
.run code{background:var(--card);border:1px solid var(--line);border-radius:.5cqw;padding:.45cqw .7cqw;font-size:.98cqw}
.proof{list-style:none;padding:0;margin:0;display:flex;flex-direction:column;gap:.6cqw}.proof li{background:var(--evidence-w);border-radius:.6cqw;padding:.6cqw .8cqw;font-size:1.02cqw}.proof p{margin:0}
/* tables */
table.matrix{width:100%%;border-collapse:separate;border-spacing:.25cqw;font-size:.85cqw;table-layout:fixed;margin:-.25cqw}
.mx-count{margin-bottom:.4cqw}.mx-count b{font-size:1.7cqw}
table.matrix thead th{font:700 .82cqw/1.2 Mono,monospace;letter-spacing:.08em;text-transform:uppercase;color:var(--dim);text-align:left;padding:0 .5cqw}
table.matrix thead th:first-child{width:17%%}
table.matrix tbody th{font:600 1.05cqw/1.1 Head,sans-serif;color:var(--h);text-align:left;background:var(--card);padding:.3cqw .6cqw;border-left:.45cqw solid var(--hf);border-radius:.5cqw}
table.matrix td{vertical-align:top;padding:.25cqw .4cqw;border-radius:.5cqw;line-height:1.2;overflow-wrap:anywhere}
table.matrix td.cov{background:var(--card);box-shadow:inset 0 0 0 .08cqw var(--hw)}
table.matrix td.cov code{display:inline-block;font-size:.72cqw;margin:0 .2cqw .15cqw 0;max-width:100%%;overflow-wrap:anywhere;padding:.05cqw .3cqw;border-radius:.3cqw;background:var(--hw);color:var(--ink)}
table.matrix td.cov code.cc{background:none;box-shadow:inset 0 0 0 .08cqw var(--hf)}
table.matrix .mut{display:inline-block;font:700 .78cqw/1 Mono,monospace;color:var(--h);padding:.15cqw .3cqw;border:.08cqw solid var(--hf);border-radius:1cqw}
table.matrix td.gap{color:var(--dim);background:repeating-linear-gradient(135deg,transparent 0 .5cqw,color-mix(in srgb,var(--line) 55%%,transparent) .5cqw 1cqw);box-shadow:inset 0 0 0 .08cqw var(--line)}
table.matrix td.gap span{font:700 .7cqw/1 Mono,monospace;text-transform:uppercase;letter-spacing:.08em;color:var(--dim)}
table.matrix td.gap small{display:block;font-size:.68cqw;margin-top:.1cqw;line-height:1.15}
table.matrix td.na{color:var(--dim);background:transparent;box-shadow:inset 0 0 0 .08cqw var(--line)}
table.matrix td.na span{font:700 .7cqw/1 Mono,monospace;text-transform:uppercase;letter-spacing:.08em}
table.matrix td.na small{display:block;font-size:.68cqw;margin-top:.1cqw;line-height:1.15}
table.matrix.roomy{font-size:1.05cqw;flex:1}table.matrix.roomy tbody th{font-size:1.35cqw}table.matrix.roomy td.cov code{font-size:.88cqw}table.matrix.roomy td.gap small,table.matrix.roomy td.na small{font-size:.9cqw}table.matrix.roomy td.na span,table.matrix.roomy td.gap span,table.matrix.roomy .mut{font-size:.9cqw}table.matrix.roomy td{padding:.5cqw .6cqw}
.flow-count b.gapn{color:var(--dim)}.flow-count b.mutn{color:var(--h)}
table.grid{width:100%%;border-collapse:separate;border-spacing:0 .35cqw;font-size:1.04cqw}
table.grid th{text-align:left;font:700 .85cqw/1.2 Mono,monospace;letter-spacing:.08em;text-transform:uppercase;color:var(--dim);padding:0 .8cqw}
table.grid td,table.grid tbody th{background:var(--card);padding:.6cqw .8cqw;vertical-align:top;line-height:1.35}
table.grid tbody th{font:600 1.25cqw/1.15 Head,sans-serif;color:var(--h);text-transform:none;letter-spacing:0}
table.grid tbody tr td:first-child,table.grid tbody tr th:first-child{border-left:.45cqw solid var(--hf);border-radius:.6cqw 0 0 .6cqw}
table.grid tbody tr td:last-child{border-radius:0 .6cqw .6cqw 0}
/* status board */
.board{display:grid;grid-template-columns:repeat(%(ms)d,1fr);gap:.9cqw;flex:1;min-height:0}
.ms{background:var(--card);border:1px solid var(--line);border-radius:.8cqw;padding:.8cqw}
.ms h3{font-size:1.3cqw;display:flex;justify-content:space-between}.ms h3 span{font-family:Mono,monospace;font-size:1cqw;color:var(--dim)}
.ms ul{list-style:none;margin:0;padding:0;display:flex;flex-direction:column;gap:.4cqw}
.ms li{display:grid;grid-template-columns:1.1cqw 1fr;column-gap:.5cqw;font-size:.92cqw;line-height:1.25}
.ms li i{width:1cqw;height:1cqw;border-radius:50%%;margin-top:.15cqw;grid-row:span 2}
.ms li em{font:700 .86cqw Mono,monospace;text-transform:uppercase;font-style:normal;letter-spacing:.06em}
.ms li.st-done i{background:var(--memory-f)}.ms li.st-done em{color:var(--memory)}
.ms li.st-todo i,.ms li.st-blocked i,.ms li.st-doing i{border:.18cqw dashed var(--control-f)}.ms li.st-todo em{color:var(--control)}
/* risks */
.risks{display:grid;grid-template-columns:1.55fr 1fr;gap:1.6cqw;flex:1;min-height:0}
.next{background:var(--control-w);border-radius:.8cqw;padding:1cqw;font-size:.98cqw}.next ul{margin:0;padding-left:1.1cqw}.next li{margin:.35cqw 0}.next span{color:var(--dim)}
/* closing */
.closing{display:flex;flex-direction:column;flex:1}.closing-line{font:600 2.6cqw/1.3 Head,sans-serif;max-width:80%%;margin:0 0 1.6cqw}
.cmds{list-style:none;padding:0;margin:0;display:grid;grid-template-columns:1fr 1fr;gap:.7cqw 1.4cqw}
.cmds li{display:flex;flex-direction:column;background:var(--card);border:1px solid var(--line);border-radius:.6cqw;padding:.6cqw .9cqw}
.cmds code{color:var(--evidence);font-size:1.08cqw}.cmds span{color:var(--dim);font-size:1cqw}
.closing-foot{margin-top:auto;color:var(--dim)}
/* deck mode (JavaScript on): one slide at a time, scaled to the window */
.deck body{overflow:hidden}
.deck main{height:100vh;display:grid;place-items:center}
.deck .slide{position:absolute;inset:0;margin:auto;width:min(100vw,177.78vh);max-width:none;border-radius:0;visibility:hidden;opacity:0;transition:opacity .35s}
.deck .slide.current{visibility:visible;opacity:1}
.deck.overview body{overflow:auto}.deck.overview main{height:auto;display:grid;grid-template-columns:repeat(4,1fr);gap:1.2rem;padding:1.2rem}
.deck.overview .slide{position:relative;width:100%%;visibility:visible;opacity:1;cursor:pointer;border-radius:.6rem;outline:3px solid transparent}
.deck.overview .slide.current{outline-color:var(--evidence-f)}
.hud{display:none}
/* speaker view (S): this slide large, the next one small, notes and clock */
#presenter[hidden]{display:none}
.deck.speaker body{background:var(--bg)}
.deck.speaker .slide{inset:auto;margin:0;left:1.2vw;top:1.2vw;width:min(63vw,calc(62vh * 16 / 9));border-radius:.5rem;box-shadow:0 0 0 1px var(--line)}
.deck.speaker .slide.nextup{visibility:visible;opacity:.92;left:auto;right:1.2vw;width:33vw;pointer-events:none;transition:none}
.deck.speaker .progress{display:none}
#presenter{position:fixed;z-index:4;left:1.2vw;right:1.2vw;top:calc(min(63vw, calc(62vh * 16 / 9)) * 9 / 16 + 1.2vw + 1rem);bottom:3.6rem;display:grid;grid-template-columns:min(63vw, calc(62vh * 16 / 9)) 1fr;gap:1.2vw;font-size:clamp(14px,1.25vw,22px);line-height:1.45}
.p-notes{overflow:auto;background:var(--card);border:1px solid var(--line);border-radius:.6rem;padding:.8rem 1.1rem}
.p-notes p{margin:0 0 .6em}.p-notes .none{color:var(--dim)}
.p-side{display:flex;flex-direction:column;gap:.6rem;margin-top:calc(33vw * 9 / 16 - min(63vw, calc(62vh * 16 / 9)) * 9 / 16)}
.p-next{margin:0;color:var(--dim);font:600 1em/1.3 Head,sans-serif}
.p-clock{display:grid;grid-template-columns:repeat(3,1fr);gap:.5rem}.p-clock div{background:var(--card);border:1px solid var(--line);border-radius:.5rem;padding:.4rem .6rem}
.p-clock b{display:block;font:600 1.8em/1.1 Mono,monospace;color:var(--ink)}.p-clock span{color:var(--dim);font-size:.75em}
#p-pace[data-pace=behind]{color:var(--control)}#p-pace[data-pace=ahead],#p-pace[data-pace=onpace]{color:var(--memory)}#p-pace{font-size:1.2em}
.p-bars{position:relative;height:.5rem;background:var(--line);border-radius:.25rem;overflow:hidden}
.p-bars i{position:absolute;left:0;top:0;bottom:0;border-radius:.25rem}#p-want{background:var(--dim);opacity:.5}#p-have{height:.25rem;background:var(--evidence-f)}
.p-keys{margin:auto 0 0;color:var(--dim);font-size:.75em}
.deck .folio span:last-child{visibility:hidden}
.deck .hud{display:flex;position:fixed;right:1rem;bottom:1rem;gap:.4rem;z-index:5;font:500 .85rem Mono,monospace}
.hud button{font:inherit;background:var(--card);color:var(--ink);border:1px solid var(--line);border-radius:.5rem;padding:.35rem .7rem;cursor:pointer}
.hud button:focus-visible{outline:3px solid var(--evidence-f)}
.progress{position:fixed;left:0;bottom:0;height:3px;background:var(--evidence-f);z-index:6;transition:width .35s}
.intro{max-width:1600px;margin:1.6rem auto 1rem;padding:0 1rem;color:var(--dim);line-height:1.5}.deck .intro{display:none}
/* phones: no deck, the slides reflow one under another at a readable size */
@media (max-width:760px){
  .slide{--u:13px;aspect-ratio:auto;container-type:normal;border-radius:0;margin-bottom:1rem}
  .inner{position:relative;inset:auto;padding:22px 16px 46px}
  .lede,.cover-sub,.stats,.closing-line{max-width:none}
  h2{font-size:30px}.cover-title{font-size:64px}.cover-sub{font-size:24px}.closing-line{font-size:22px}
  .stats,.points.cols2,.points.cols3,.pin-cols,.area,.drill ul,.flow,.flow-notes,.ladder,.board,.risks,.cmds{grid-template-columns:1fr}
  .chain,.figure{flex-direction:column;max-height:none}.arrow{transform:rotate(90deg);margin:.4rem auto}
  .figure img{flex:none;height:auto;max-height:60vh}
  .bar{grid-template-columns:1fr 1fr}.bar-name{grid-column:1/-1}
  .rungs.tight li{line-height:1.35}
  .rungs li{grid-template-columns:calc(2.4cqw) 1fr}.rungs li h3{grid-row:auto}.rungs li p{grid-column:2}
  table.grid,table.grid tbody,table.grid tr,table.grid td,table.grid tbody th{display:block}
  table.matrix,table.matrix tbody,table.matrix tr,table.matrix td,table.matrix tbody th{display:block}
  table.matrix thead{display:none}table.matrix tr{margin-bottom:10px}table.matrix td{margin-top:4px}
  table.matrix td.cov code,table.matrix .mut,table.matrix td.gap span,table.matrix td.gap small,table.matrix td.na span,table.matrix td.na small{font-size:12px}
  table.matrix td::before{content:attr(data-m);display:block;font:700 11px/1.3 Mono,monospace;text-transform:uppercase;color:var(--dim)}
  table.grid thead{display:none}table.grid tr{margin-bottom:8px}
  table.grid tbody tr td:first-child,table.grid tbody tr th:first-child{border-radius:8px 8px 0 0}
  table.grid tbody tr td:last-child{border-radius:0 0 8px 8px;border-left:.45cqw solid var(--hf)}
  table.grid tbody tr td{border-left:.45cqw solid var(--hf)}
  .folio{position:absolute}
  .kicker,.big-num{line-height:1.35}
}
@media (prefers-reduced-motion:reduce){*,*::before,*::after{animation:none!important;transition:none!important}}
@media print{@page{size:13.333in 7.5in;margin:0}
  html,body{background:none}.intro,.hud,.progress,#presenter{display:none!important}
  .slide,.deck .slide{position:relative;visibility:visible;opacity:1;width:13.333in;height:7.5in;margin:0;border-radius:0;box-shadow:none;break-after:page;page-break-after:always}
  .deck main{height:auto;display:block}*{animation:none!important}}
"""

JS = r"""
(function(){
var d=document.documentElement,s=[].slice.call(document.querySelectorAll('.slide')),n=0,bar=document.querySelector('.progress'),
    cnt=document.getElementById('count');
if(matchMedia('(max-width:760px)').matches)return;
d.classList.add('deck');
function show(i,push){n=Math.max(0,Math.min(s.length-1,i));
  s.forEach(function(x,j){var on=j===n;x.classList.toggle('current',on);x.setAttribute('aria-hidden',on?'false':'true');
    if(on){x.querySelectorAll('[style*="--i"],.bar-fill,.node,.rungs li').forEach(function(e){e.style.animation='none';e.offsetHeight;e.style.animation='';});}});
  bar.style.width=((n+1)/s.length*100)+'%';cnt.textContent=(n+1)+' / '+s.length;
  if(push!==false)history.replaceState(null,'','#'+(n+1));
  if(ch&&!quiet)ch.postMessage(n);quiet=false;
  if(sp)speak();}
/* speaker view (S): this slide, the next one, its notes and the clock; a second copy of the page
   (the audience's) follows along through the browser's storage event */
var sp=false,ch=null,quiet=false,tStart=0,tSlide=0,shown=-1,pv=document.getElementById('presenter'),
    mins=+pv.getAttribute('data-minutes')||0,tick=null;
var key='review:'+location.pathname;
try{localStorage.getItem(key);ch={postMessage:function(i){try{localStorage.setItem(key,i+' '+Date.now());}catch(_){}}};
  window.addEventListener('storage',function(e){if(e.key===key&&e.newValue){quiet=true;show(parseInt(e.newValue,10));}});}catch(_){ch=null;}
function mmss(ms){var t=Math.max(0,Math.round(ms/1000));return Math.floor(t/60)+':'+('0'+t%60).slice(-2);}
function clock(){var now=Date.now();document.getElementById('p-all').textContent=mmss(now-tStart);
  document.getElementById('p-one').textContent=mmss(now-tSlide);
  if(mins){var want=(now-tStart)/(mins*60000),have=(n+1)/s.length,p=document.getElementById('p-pace');
    p.textContent=have+0.5/s.length<want?'behind':(have-1.5/s.length>want?'ahead':'on pace');p.setAttribute('data-pace',p.textContent.replace(' ',''));
    document.getElementById('p-want').style.width=Math.min(100,want*100)+'%';document.getElementById('p-have').style.width=have*100+'%';}}
function speak(){s.forEach(function(x,j){x.classList.toggle('nextup',j===n+1);});
  if(shown!==n){tSlide=Date.now();shown=n;}
  var say=s[n].querySelector('.say');document.getElementById('p-notes').innerHTML=say?say.innerHTML:'<p class="none">No notes for this slide.</p>';
  document.getElementById('p-next').textContent=n+1<s.length?'Next: '+(s[n+1].getAttribute('aria-label')||'').replace(/^Slide \d+: /,''):'Last slide';
  clock();}
function speaker(on){sp=on;d.classList.toggle('speaker',on);pv.hidden=!on;
  if(on){tStart=tStart||Date.now();speak();tick=tick||setInterval(clock,1000);}
  else{s.forEach(function(x){x.classList.remove('nextup');});clearInterval(tick);tick=null;}}
function ov(on){d.classList.toggle('overview',on);if(!on)show(n);else s[n].scrollIntoView({block:'center'});}
function ov(on){d.classList.toggle('overview',on);if(!on)show(n);else s[n].scrollIntoView({block:'center'});}
s.forEach(function(x,j){x.addEventListener('click',function(){if(d.classList.contains('overview')){ov(false);show(j);}});});
document.addEventListener('keydown',function(e){if(e.altKey||e.ctrlKey||e.metaKey)return;var k=e.key;
  if(k==='ArrowRight'||k==='PageDown'||k===' '||k==='ArrowDown'){show(n+1);e.preventDefault();}
  else if(k==='ArrowLeft'||k==='PageUp'||k==='ArrowUp'){show(n-1);e.preventDefault();}
  else if(k==='Home'){show(0);e.preventDefault();}else if(k==='End'){show(s.length-1);e.preventDefault();}
  else if(k==='o'||k==='O'||(k==='Escape'&&d.classList.contains('overview'))){ov(!d.classList.contains('overview'));}
  else if(k==='t'||k==='T'){theme();}else if(k==='p'||k==='P'){window.print();}
  else if(k==='s'||k==='S'){speaker(!sp);}else if((k==='r'||k==='R')&&sp){tStart=Date.now();tSlide=tStart;clock();}
  else if(/^[1-9]$/.test(k)){show(+k-1);}});
function theme(){var dark=d.getAttribute('data-theme')?d.getAttribute('data-theme')==='dark':matchMedia('(prefers-color-scheme: dark)').matches;
  d.setAttribute('data-theme',dark?'light':'dark');}
document.getElementById('prev').onclick=function(){show(n-1);};document.getElementById('next').onclick=function(){show(n+1);};
document.getElementById('ovb').onclick=function(){ov(!d.classList.contains('overview'));};document.getElementById('thb').onclick=theme;
document.getElementById('spb').onclick=function(){speaker(!sp);};
var t0=null;document.addEventListener('touchstart',function(e){t0=e.touches[0].clientX;},{passive:true});
document.addEventListener('touchend',function(e){if(t0===null)return;var dx=e.changedTouches[0].clientX-t0;if(Math.abs(dx)>50)show(n+(dx<0?1:-1));t0=null;});
function fromHash(){var h=parseInt(location.hash.slice(1),10);quiet=true;show(isNaN(h)?0:h-1,false);}
window.addEventListener('hashchange',fromHash);fromHash();
})();
"""


def build(root):
    src = Sources(root)
    cfg = src.cfg
    slides = cfg["slides"]
    out = []
    for i, s in enumerate(slides):
        if s.get("type") not in TYPES:
            src.problems.append(f"slide {i + 1}: unknown type {s.get('type')!r}")
            continue
        body = RENDER[s["type"]](src, s)
        head = ""
        if s["type"] != "cover":
            head = (f'<p class="eyebrow" data-hue="{esc(s.get("hue", "evidence"))}">{esc(s.get("eyebrow", ""))}</p>'
                    f'<h2>{esc(s["title"])}</h2>' + (f'<p class="lede">{md(s["lede"])}</p>' if s.get("lede") else ""))
        sid = f"s{i + 1}"
        title = s.get("title") or cfg["chip"]
        out.append(f'<section class="slide t-{s["type"]}" id="{sid}" aria-label="Slide {i + 1}: {esc(title)}" '
                   f'data-hue="{esc(s.get("hue", "evidence"))}"><div class="inner">{head}{body}</div>'
                   + (f'<div class="say" hidden>{"".join(f"<p>{md(p)}</p>" for p in s["say"])}</div>' if s.get("say") else "") +
                   f'<div class="folio"><span>{esc(cfg["chip"])} · {esc(cfg["review_name"])}</span>'
                   f'<span>{i + 1} / {len(slides)}</span></div></section>')
    fonts = {k: data_uri(root, v) for k, v in FONTS.items()}
    light, dark, sel = hue_css()
    # every cqw in the stylesheet goes through --u, so the phone layout can fix the unit
    # (on the template, before the fonts' base64 goes in)
    tpl = re.sub(r"(?<![\w.])(\.?\d[\d.]*)cqw", r"calc(\1 * var(--u))", CSS.replace("--u:1cqw", "--u:1CQW")).replace("1CQW", "1cqw")
    css = tpl % dict(fonts, light=light, dark=dark, sel=sel, ms=len(src.progress["milestones"]))

    page = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{esc(cfg["chip"])} · {esc(cfg["review_name"])}</title>
<meta name="description" content="{esc(cfg["description"])}">
<!-- generated by docs/tools/review.py from docs/review.json and the repository's own data; do not edit -->
<style>{css}</style>
</head>
<body>
<a class="skip" href="#s1">Skip to the first slide</a>
<div class="intro"><p>{esc(cfg["chip"])} · {esc(cfg["review_name"])}. Arrow keys or Page Up/Down move between slides, O shows them all,
T switches light and dark, P prints one slide per page, S opens the speaker view.</p></div>
<main>
{"".join(out)}
</main>
<nav class="hud" aria-label="Slide controls"><button id="prev" aria-label="Previous slide">←</button><span id="count" aria-live="polite" style="align-self:center;padding:0 .3rem"></span>
<button id="next" aria-label="Next slide">→</button><button id="ovb">Overview (O)</button><button id="spb">Speaker (S)</button><button id="thb">Theme (T)</button></nav>
<aside id="presenter" hidden aria-label="Speaker view" data-minutes="{int(cfg.get("minutes", 0))}"><div class="p-notes" id="p-notes" aria-live="polite"></div>
<div class="p-side"><p id="p-next" class="p-next"></p><div class="p-clock"><div><b id="p-all">0:00</b><span>talk</span></div><div><b id="p-one">0:00</b><span>this slide</span></div>
<div><b id="p-pace" data-pace="">{"" if cfg.get("minutes") else "no target"}</b><span>{esc(f"pace, {int(cfg['minutes'])} min talk") if cfg.get("minutes") else "set minutes in review.json"}</span></div></div>
<div class="p-bars" aria-hidden="true"><i id="p-want"></i><i id="p-have"></i></div><p class="p-keys">S closes the speaker view, R restarts the clock. Open this page in a second window for the audience: it follows this one.</p></div></aside>
<div class="progress" aria-hidden="true"></div>
<script>{JS}</script>
</body>
</html>
"""
    return page, src


# ---------------------------------------------------------------- rules

NUM = re.compile(r"(?<![\w\[.^/-])\d[\d,.]*(?![\w\]])")
FREE = ("kicker", "headline", "lede", "note", "caption", "sub", "line", "foot", "what", "risk", "head", "big_note", "say")


# names that contain a digit but state no quantity
NAMES = ("Basys 3",)


def nums(text):
    if isinstance(text, list):
        text = " ".join(t for t in text if isinstance(t, str))
    for n in NAMES:
        text = (text or "").replace(n, "")
    return {n.rstrip(".,") for n in NUM.findall(text or "")}


def source_text(src, it):
    if "progress" in it:
        st = src.step(it["progress"]) or {}
        e = st.get("evidence", {})
        return " ".join(str(x) for x in (st.get("step", ""), st.get("next", ""), e.get("result", ""),
                                          e.get("version", ""), e.get("command", "")))
    if "datasheet" in it:
        c = src.claim(it["datasheet"]) or {}
        return c.get("text", "")
    return it.get("text", "")


def problems(root, page_src):
    """Every rule a slide must keep. A number needs evidence: a plain-prose field may
    not hold one; an item that rewords a cited claim or step may only use numbers
    that the claim or step itself states."""
    page, src = page_src
    bad = list(src.problems)
    cfg = src.cfg
    claims = []
    for i, s in enumerate(cfg["slides"]):
        where = f"slide {i + 1} ({s.get('title', s.get('type'))})"
        for k in FREE:
            if nums(s.get(k)):
                bad.append(f"{where}: {k} {str(s[k])[:50]!r} states a number with no evidence")
        for key in ("items", "links", "stages", "notes", "rows", "risks", "proof", "stats", "rungs", "commands"):
            for it in s.get(key, []):
                for k in FREE:
                    if nums(it.get(k)):
                        bad.append(f"{where}: {k} {it[k][:50]!r} states a number with no evidence")
                for c in it.get("cells", []):
                    if nums(c) and not ("label" in it or "progress" in it or "datasheet" in it):
                        bad.append(f"{where}: cell {c[:40]!r} states a number with no evidence")
                if "label" in it:
                    claims.append(it)
                elif key == "rungs":
                    t = it.get("observe", "") + " " + it.get("pass", "")
                    if nums(t):
                        if not it.get("verify"):
                            bad.append(f"{where}: rung {it['rung']} states a number with no verify pattern")
                        else:
                            claims.append({"text": t, "label": "design", "verify": it["verify"]})
                elif "progress" in it or "datasheet" in it:
                    if it.get("big"):
                        extra = nums(it["big"]) - nums(source_text(src, it))
                        if extra:
                            bad.append(f"{where}: {it['big']!r} states {sorted(extra)}, which its source does not")
                    if it.get("text"):
                        extra = nums(it["text"]) - nums(source_text(src, it))
                        if extra:
                            bad.append(f"{where}: {it['text'][:40]!r} states {sorted(extra)}, which its source does not")
                elif "text" in it and nums(it["text"]):
                    bad.append(f"{where}: {it['text'][:50]!r} has a number but no evidence (label, progress or datasheet)")
        for c in s.get("commands", []):
            m = re.fullmatch(r"make -C (\S+) ([\w-]+(?: [\w-]+)*)(?: \S+=\S+)*", c["cmd"])
            if m:
                mk = read(root, f"{m.group(1)}/Makefile") if os.path.exists(os.path.join(root, m.group(1), "Makefile")) else ""
                for t in m.group(2).split():
                    if not re.search(r"^" + re.escape(t) + r":", mk, re.M):
                        bad.append(f"{where}: no target '{t}' in {m.group(1)}/Makefile")
        if s.get("image") and not os.path.exists(os.path.join(root, s["image"])):
            bad.append(f"{where}: image {s['image']} missing")
    bad += datasheet.claim_problems(root, {"sections": [{"title": "review.json", "claims": claims}]})
    # the area drill-down must account for every square micron of the atlas
    blocks, hier, rootp = area_tree(src.atlas)
    own_sum = sum(src.atlas["area"]["modules_um2"].get(b["module"], 0.0) for b in blocks.values())
    if abs(hier(rootp) - own_sum) > 0.5:
        bad.append(f"area: hierarchy sums to {hier(rootp):.1f} um2, modules to {own_sum:.1f}")
    for b in blocks.values():
        if b.get("category") not in spectrum.HUES:
            bad.append(f"area: block {b['path']} has no colour category")
    return bad


def check(root):
    page_src = build(root)
    bad = problems(root, page_src)
    try:
        cur = read(root, OUT)
    except OSError:
        cur = ""
    if cur != page_src[0]:
        bad.append(f"{OUT} is stale: run python3 docs/tools/review.py")
    for b in bad:
        print("  FAIL  " + b)
    n = len(page_src[1].cfg["slides"])
    print(f"review: {n} slides, {len(bad)} problems")
    return not bad


def mutate(root, path, old, new):
    p = os.path.join(root, path)
    s = open(p, encoding="utf-8").read()
    if old not in s:
        raise SystemExit(f"mutant no longer applies: {old!r} not in {path}")
    open(p, "w", encoding="utf-8").write(s.replace(old, new, 1))


def edit_cfg(root, fn):
    p = os.path.join(root, CFG)
    cfg = json.load(open(p, encoding="utf-8"))
    fn(cfg)
    json.dump(cfg, open(p, "w", encoding="utf-8"), indent=1, ensure_ascii=False)


def first(cfg, pred):
    for s in cfg["slides"]:
        for key in ("items", "links", "stages", "notes", "rows", "risks", "proof", "stats"):
            for it in s.get(key, []):
                if pred(it):
                    return it
    raise SystemExit("mutant: no slide item matches")


def mutants(root):
    atlas = json.loads(read(root, "docs/site/data/atlas.json"))
    mod = sorted(atlas["area"]["modules_um2"], key=lambda k: -atlas["area"]["modules_um2"][k])[0]
    cfg = json.loads(read(root, CFG))
    lad = next(s for s in cfg["slides"] if s["type"] == "ladder")
    prog_ref = first(cfg, lambda it: "progress" in it)["progress"]
    ms, _, st = prog_ref.partition(" / ")
    cases = [
        ("the page is edited by hand", lambda r: mutate(r, OUT, "</main>", "<p>hand edit</p></main>")),
        ("a module's measured area changes in the atlas (the slide is now stale)",
         lambda r: mutate(r, "docs/site/data/atlas.json", f'"{mod}": {atlas["area"]["modules_um2"][mod]}',
                          f'"{mod}": {atlas["area"]["modules_um2"][mod] + 100}')),
        ("a progress step a slide cites is renamed",
         lambda r: mutate(r, "docs/progress.json", f'"step": "{st}"', f'"step": "{st} (renamed)"')),
        ("a progress step a slide shows as done goes back to todo",
         lambda r: mutate(r, "docs/progress.json", f'"step": "{st}",\n          "state": "done"',
                          f'"step": "{st}",\n          "state": "todo"') if f'"step": "{st}",\n          "state": "done"' in read(r, "docs/progress.json")
         else mutate(r, "docs/progress.json", f'"step": "{st}", "state": "done"', f'"step": "{st}", "state": "todo"')),
        ("a measured claim loses its command",
         lambda r: edit_cfg(r, lambda c: first(c, lambda it: it.get("label") == "measured").pop("command"))),
        ("a design claim's pattern no longer matches its file",
         lambda r: edit_cfg(r, lambda c: first(c, lambda it: it.get("label") == "design")["verify"][0].update(pattern="no such text anywhere 1234"))),
        ("a number appears in prose with no evidence",
         lambda r: edit_cfg(r, lambda c: first(c, lambda it: "text" in it and "label" not in it and "progress" not in it and "datasheet" not in it).update(text="runs at 99 MHz"))),
        ("a headline number is rounded away from its measurement",
         lambda r: edit_cfg(r, lambda c: first(c, lambda it: "big" in it and "progress" in it and any(ch.isdigit() for ch in it["big"])).update(big="120 MHz"))),
        ("a datasheet claim a slide cites is reworded away",
         lambda r: edit_cfg(r, lambda c: first(c, lambda it: "datasheet" in it).update(datasheet=first(c, lambda it: "datasheet" in it)["datasheet"] + "zzz"))),
        ("the ladder's source drops a rung",
         lambda r: mutate(r, lad["source"]["file"], f'"{lad["rungs"][-1]["rung"]}"', f'"{lad["rungs"][-1]["rung"]}x"')),
        ("a speaker note states a number with no evidence",
         lambda r: edit_cfg(r, lambda c: next(s for s in c["slides"] if s.get("say"))["say"].append("It runs at 99 MHz."))),
        ("the verification plan names a gate-level test that does not exist",
         lambda r: mutate(r, vplan.CFG, '"gl": ["', '"gl": ["test_no_such_test", "')),
        ("the closing slide names a make target that does not exist",
         lambda r: edit_cfg(r, lambda c: next(s for s in c["slides"] if s["type"] == "closing")["commands"][0].update(cmd="make -C test no-such-target"))),
    ]
    caught = 0
    for name, fn in cases:
        tmp = tempfile.mkdtemp()
        try:
            dst = os.path.join(tmp, "repo")
            shutil.copytree(root, dst, ignore=shutil.ignore_patterns(".git", "*.vcd", "*.vvp", "sim_build", ".zig-cache*", "build", "runs"))
            fn(dst)
            r = subprocess.run([sys.executable, os.path.join(dst, "docs/tools/review.py"), "--check", "--root", dst],
                               capture_output=True, text=True)
            ok = r.returncode != 0
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        caught += ok
        print(("  caught  " if ok else "  MISSED  ") + name)
    print(f"review mutants: {caught}/{len(cases)} caught")
    return caught == len(cases)


def main():
    args = sys.argv[1:]
    root = os.path.abspath(os.path.join(HERE, "..", ".."))
    if "--root" in args:
        root = args[args.index("--root") + 1]
    if "--check" in args:
        sys.exit(0 if check(root) else 1)
    if "--mutants" in args:
        sys.exit(0 if mutants(root) else 1)
    page, src = build(root)
    bad = problems(root, (page, src))
    for b in bad:
        print("  FAIL  " + b)
    with open(os.path.join(root, OUT), "w", encoding="utf-8") as f:
        f.write(page)
    print(f"wrote {OUT}: {len(src.cfg['slides'])} slides, {len(page) // 1024} KB, {len(bad)} problems")
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
