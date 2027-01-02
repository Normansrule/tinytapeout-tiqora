#!/usr/bin/env python3
"""blueprint.py — the whole design as one blueprint sheet, drawn from the atlas.

    python3 docs/tools/blueprint.py            write docs/images/blueprint.svg (README)
                                               and docs/site/blueprint.html (interactive)
    python3 docs/tools/blueprint.py --check    fail if either file is out of date, or if
                                               the drawing disagrees with the atlas
    python3 docs/tools/blueprint.py --mutants  show that --check catches broken drawings

Shared unchanged by tiqora-skywater130 and tinytapeout-tiqora.

Nothing here is typed in by hand. Every box, port, bus width, flip-flop count and
area on the sheet comes from docs/site/data/atlas.json, which atlas.py builds from
Yosys elaborating the submitted RTL (and `atlas.py --check` keeps in step with the
RTL); the die outline comes from docs/site/site.json and the clock from info.yaml.

How the sheet is drawn:

  views    one view per module that has submodules (the pin wrapper is drawn as
           the pad frame around the first one). Inside a view, each child is a box;
           a module's own cells, outside its children, are a box called
           "own logic" (its area is the module's measured area, which excludes its
           children). A view's frame carries the module's ports: inputs on the left,
           outputs on the right.
  buses    every net the atlas lists between two blocks of a view. Nets between the
           same two blocks share one line; the slash and number give its width in
           bits, counted once per receiving port. Nets that reach three or more
           blocks (clk, rst) are drawn as flags, the usual schematic shorthand.
           Tied-off inputs get the ground symbol. A vector assembled from several
           blocks' outputs (atlas: more than one driver block) goes into the
           module's own logic, where it is assembled, unless its parts already
           have nets of their own.
  open     a port with no net at that level ends in an open circle: the atlas
           records nothing there (used inside the module, or unused; see the atlas).
  area     the "to scale" view packs each module's measured own-cell area
           (squarified) inside the tile's die outline at the same scale. It shows
           how much of the die the cells fill, not where the placer put them.

Wires only run in the gutters between boxes, so by construction none crosses a
box; --check verifies that anyway, together with: every atlas block drawn exactly
once, every net accounted for exactly once, every printed number equal to the
atlas, and both outputs byte-identical to a fresh build.
"""
import base64, copy, hashlib, itertools, json, math, os, re, sys
from html import escape as _esc

ATLAS = "docs/site/data/atlas.json"
SITE = "docs/site/site.json"
FONT = "docs/site/lib/fonts/atkinson-hyperlegible-mono-latin-wght-normal.woff2"
SVG_OUT = "docs/images/blueprint.svg"
HTML_OUT = "docs/site/blueprint.html"

CW = 0.6            # Atkinson Hyperlegible Mono advance, in em
PITCH = 12          # spacing of wire tracks in a gutter
SLOT = 17           # spacing of attach points on a box side
HPITCH = 18         # spacing of tracks in a horizontal gutter (room for a label)
HEAD = 80           # box header: name, module, area, flip-flops
GLOBAL_FANOUT = 3   # a net reaching this many blocks is drawn as flags


def esc(s):
    return _esc(str(s), quote=True)


def tw(s, size, ls=0.0):
    """Width of a string in the monospace font; ls = letter-spacing in em."""
    return len(s) * (CW + ls) * size


def fnum(v, nd=1):
    return f"{v:,.{nd}f}"


def short(path):
    return path.rsplit("/", 1)[-1]


def compress(names, limit=30):
    """Port names as a label: shared prefixes folded (dmem_addr, dmem_be -> dmem_*)."""
    names = sorted(set(names))
    groups = {}
    for n in names:
        p = n.split("_", 1)[0] + "_" if "_" in n else n
        groups.setdefault(p, []).append(n)
    parts = []
    for p, ns in sorted(groups.items()):
        parts.append(p + "*" if len(ns) > 1 and p.endswith("_") else ns[0] if len(ns) == 1 else p)
    s = " ".join(parts)
    return s if len(s) <= limit else s[:limit - 1] + "…"


def info_clock():
    m = re.search(r"^\s*clock_hz:\s*(\d+)", open("info.yaml").read(), re.M)
    return int(m.group(1)) if m else None


# ------------------------------------------------------------------ the model
def build_model(atlas):
    """Turn the atlas into views: nodes, buses, flags, ties, open ports."""
    blocks = {b["path"]: b for b in atlas["blocks"]}
    area = atlas["area"]["modules_um2"]
    top = atlas["top"]
    kids = {p: [] for p in blocks}
    for p in blocks:
        if "/" in p:
            kids[p.rsplit("/", 1)[0]].append(p)
    for p in kids:
        kids[p].sort()
    nets_in = {}
    for n in atlas["nets"]:
        nets_in.setdefault(n["in"], []).append(n)

    def portdir(path, port):
        for q in blocks[path]["ports"]:
            if q["name"] == port:
                return q["dir"]
        raise SystemExit(f"blueprint.py: atlas net names port {path}.{port}, which the atlas block does not have")

    views = []
    for parent in sorted(blocks, key=lambda p: (p.count("/"), p)):
        if not kids[parent] or parent == top:
            continue
        views.append(level(parent, kids[parent], nets_in.get(parent, []), blocks, portdir))
    # the wrapper: its nets join the pads to the first view's frame
    wrap = level(top, kids[top], nets_in.get(top, []), blocks, portdir)
    return {"views": views, "wrapper": wrap, "blocks": blocks, "area": area, "kids": kids}


def level(parent, children, nets, blocks, portdir):
    SELF = parent + "#own"
    has_self = False
    buses = {}          # (a, b) sorted -> {nets, a_ports, b_ports, ab_bits{port}, ba_bits{port}}
    frame = {}          # (node, "in"/"out") -> {ports{name: bits}, nets}
    flags = {}          # net -> {"src": port or None, "loads": {node: [ports]}}
    ties = {}           # node -> {ports{name:bits}}
    used = {}           # node -> set(ports) touched by some net
    account = {}        # net index -> how it was drawn (for --check)

    def touch(node, port):
        used.setdefault(node, set()).add(port)

    def endpoint(e):
        """(node, port, side) for a net endpoint; parent block = frame port."""
        if e["block"] == parent:
            return ("FRAME", e["port"], portdir(parent, e["port"]))
        return (e["block"], e["port"], None)

    def add_bus(src, sp, dst, dp, bits, net):
        a, b = sorted([src, dst])
        bus = buses.setdefault((a, b), {"nets": [], "ports": {a: set(), b: set()}, "bits": {}})
        if net not in bus["nets"]:
            bus["nets"].append(net)
        bus["ports"][src].add(sp)
        bus["ports"][dst].add(dp)
        key = (dst, dp)
        bus["bits"][key] = max(bus["bits"].get(key, 0), bits)
        bus.setdefault("dir", set()).add((src, dst))
        touch(src, sp)
        touch(dst, dp)

    def add_frame(node, port_node, fport, side, bits, net):
        f = frame.setdefault((node, side), {"ports": {}, "nets": [], "node_ports": set()})
        f["ports"][fport] = max(f["ports"].get(fport, 0), bits)
        f["node_ports"].add(port_node)
        if net not in f["nets"]:
            f["nets"].append(net)
        touch(node, port_node)
        touch("FRAME", fport)

    # single-driver (driver, port) pairs, to tell which parts of an assembled vector
    # already have a net of their own
    covered = set()
    for n in nets:
        dblocks = {d["block"] for d in n["drivers"]}
        if len(dblocks) == 1:
            for d in n["drivers"]:
                covered.add((d["block"], d["port"]))

    for i, n in enumerate(nets):
        name = n["net"]
        if not n["drivers"]:
            if n["const_bits"]:
                for l in n["loads"]:
                    node, port, side = endpoint(l)
                    t = ties.setdefault(node if node != "FRAME" else "FRAME", {})
                    t[port] = t.get(port, 0) + l["bits"]
                    touch(node, port)
                account[i] = "tie"
                continue
            drivers = [{"block": SELF, "port": name, "bits": n["width"]}]
            has_self = True
        else:
            drivers = n["drivers"]
        dblocks = sorted({d["block"] for d in drivers})
        loads = n["loads"]
        if len(dblocks) > 1:
            # an assembled vector: parts without a net of their own go into own logic
            todo = [d for d in drivers if (d["block"], d["port"]) not in covered]
            for d in todo:
                node, port, side = endpoint(d) if d["block"] != SELF else (SELF, d["port"], None)
                if node == "FRAME":
                    add_frame(SELF, name, port, "in", d["bits"], name)
                else:
                    add_bus(node, port, SELF, name, d["bits"], name)
                has_self = True
            account[i] = "assembled" if todo else "covered"
            continue
        # one driver block
        load_nodes = {}
        for l in loads:
            node, port, side = endpoint(l)
            load_nodes.setdefault(node, []).append((port, l["bits"]))
        d0 = drivers[0]
        dnode, dport, dside = endpoint(d0) if d0["block"] != SELF else (SELF, d0["port"], None)
        child_loads = [k for k in load_nodes if k != "FRAME"]
        if len(child_loads) >= GLOBAL_FANOUT:
            flags[name] = {"src": (dnode, dport), "loads": {k: [p for p, _ in v] for k, v in load_nodes.items()}}
            touch(dnode, dport)
            for k, v in load_nodes.items():
                for p, _ in v:
                    touch(k, p)
            account[i] = "flag"
            continue
        for k, v in sorted(load_nodes.items()):
            for port, bits in v:
                if dnode == "FRAME" and k == "FRAME":
                    continue                    # a feed-through: nothing to draw inside
                if dnode == "FRAME":
                    add_frame(k, port, dport, "in", bits, name)
                elif k == "FRAME":
                    add_frame(dnode, dport, port, "out", bits, name)
                elif k == dnode:
                    touch(k, port)              # a block feeding itself: not a bus
                else:
                    add_bus(dnode, dport, k, port, bits, name)
        account[i] = "wire"

    # An output port that no child drives and that is not tied can only be driven by
    # the module's own statements: draw it from "own logic", dashed.
    inferred = []
    for q in blocks[parent]["ports"]:
        if q["dir"] == "output" and q["name"] not in used.get("FRAME", set()) and q["name"] not in ties.get("FRAME", {}):
            add_frame(SELF, q["name"], q["name"], "out", q["width"], "")
            frame[(SELF, "out")]["nets"] = [x for x in frame[(SELF, "out")]["nets"] if x]
            frame[(SELF, "out")].setdefault("inferred", set()).add(q["name"])
            inferred.append(q["name"])
            has_self = True
    nodes = list(children) + ([SELF] if has_self else [])
    opens = {}
    for node in nodes:
        if node == SELF:
            continue
        for q in blocks[node]["ports"]:
            if q["name"] not in used.get(node, set()):
                opens.setdefault(node, []).append(q["name"])
    frame_open = [q["name"] for q in blocks[parent]["ports"] if q["name"] not in used.get("FRAME", set())]
    return {"parent": parent, "self": SELF, "nodes": nodes, "buses": buses, "frame": frame,
            "flags": flags, "ties": ties, "opens": opens, "frame_open": frame_open,
            "account": account, "nets": nets, "inferred": inferred}


# ------------------------------------------------------------------ placement
def place(lv):
    """Grid placement: the permutation with the lowest wire cost (deterministic)."""
    nodes = lv["nodes"]
    n = len(nodes)
    ncol = max(1, min(4, math.ceil(math.sqrt(n)) + (1 if n > 4 else 0)))
    nrow = math.ceil(n / ncol)
    ncol = math.ceil(n / nrow)
    slots = [(c, r) for r in range(nrow) for c in range(ncol)]
    idx = {k: i for i, k in enumerate(nodes)}
    pairs = []
    for (a, b), bus in sorted(lv["buses"].items()):
        bits = sum(bus["bits"].values())
        pairs.append((idx[a], idx[b], 1 + math.log2(1 + bits)))
    fr = []
    for (node, side), f in sorted(lv["frame"].items()):
        fr.append((idx[node], side, 1 + math.log2(1 + sum(f["ports"].values()))))
    best, best_cost = None, None
    perms = itertools.permutations(range(len(slots)), n) if n <= 8 else [tuple(range(n))]
    for perm in perms:
        cost = 0.0
        for a, b, w in pairs:
            ca, ra = slots[perm[a]]
            cb, rb = slots[perm[b]]
            dc, dr = abs(ca - cb), abs(ra - rb)
            cost += w * (dc + dr + (0.6 if dc == 0 else 0) + (1.5 * (dc - 1) if dc > 1 else 0))
        for a, side, w in fr:
            c, r = slots[perm[a]]
            cost += w * (c if side == "in" else ncol - 1 - c) * 1.2
        if best_cost is None or cost < best_cost - 1e-9:
            best, best_cost = perm, cost
    return {nodes[i]: slots[best[i]] for i in range(n)}, ncol, nrow


# ------------------------------------------------------------------ geometry
def box_lines(lv, node, blocks, area):
    if node == lv["self"]:
        b = blocks[lv["parent"]]
        name, module = "own logic", b["module"]
        a = area.get(b["module"])
        ff = None
        cat = b["category"]
    else:
        b = blocks[node]
        name, module = short(node), b["module"]
        a = area.get(b["module"])
        ff = b["ff_bits"]
        cat = b["category"]
    l3 = (fnum(a) + " µm²") if a is not None else "not in the tile build"
    l4 = (f"{ff} FF · " if ff is not None else "") + cat.upper()
    return name, module, l3, l4


def layout_view(lv, blocks, area, kids):
    pos, ncol, nrow = place(lv)
    lv["pos"], lv["ncol"], lv["nrow"] = pos, ncol, nrow
    # routes: each a list of (kind, ...) resolved later
    sides = {}                      # (node, "L"/"R") -> [route ids]
    routes = []
    for (a, b), bus in sorted(lv["buses"].items()):
        ca, ra = pos[a]
        cb, rb = pos[b]
        if (ca, ra) > (cb, rb) and ca >= cb:
            a, b, ca, ra, cb, rb = b, a, cb, rb, ca, ra
        if ca < cb:
            r = {"kind": "bus", "a": a, "b": b, "sa": "R", "sb": "L", "ga": ca + 1, "gb": cb, "bus": bus}
        elif ca > cb:
            r = {"kind": "bus", "a": a, "b": b, "sa": "L", "sb": "R", "ga": ca, "gb": cb + 1, "bus": bus}
        else:
            r = {"kind": "bus", "a": a, "b": b, "sa": "R", "sb": "R", "ga": ca + 1, "gb": ca + 1, "bus": bus}
        if r["ga"] != r["gb"]:
            # horizontal gutter next to a, toward b
            r["h"] = ra + 1 if rb >= ra else ra
        routes.append(r)
    for (node, side), f in sorted(lv["frame"].items()):
        c, rr = pos[node]
        if side == "in":
            r = {"kind": "in", "a": node, "sa": "L", "ga": c, "f": f}
            if c > 0:
                r["h"] = rr
        else:
            r = {"kind": "out", "a": node, "sa": "R", "ga": c + 1, "f": f}
            if c < ncol - 1:
                r["h"] = rr
        routes.append(r)
    for i, r in enumerate(routes):
        sides.setdefault((r["a"], r["sa"]), []).append(i)
        if r["kind"] == "bus":
            sides.setdefault((r["b"], r["sb"]), []).append(i)

    # box sizes
    sz = {}
    for node in lv["nodes"]:
        name, module, l3, l4 = box_lines(lv, node, blocks, area)
        lab = {}
        for s in ("L", "R"):
            for i in sides.get((node, s), []):
                r = routes[i]
                if r["kind"] == "bus":
                    ports = r["bus"]["ports"][node]
                else:
                    ports = r["f"]["node_ports"]
                lab[i, s] = compress(ports, 22)
        ltxt = max([tw(v, 9.5) for (i, s), v in lab.items() if s == "L"] + [0])
        rtxt = max([tw(v, 9.5) for (i, s), v in lab.items() if s == "R"] + [0])
        notes = []
        if lv["ties"].get(node):
            t = lv["ties"][node]
            notes.append(("tie", compress(t.keys(), 24) + f" tied 0 /{sum(t.values())}"))
        if lv["opens"].get(node) and node != lv["self"]:
            notes.append(("open", "no net: " + compress(lv["opens"][node], 28)))
        w = max(tw(name, 14) + 40, tw(module, 10.5), tw(l3, 10.5), tw(l4, 9.5), ltxt + rtxt + 18,
                max([tw(t, 9.5) + 22 for _, t in notes] + [0])) + 24
        nslots = max(len(sides.get((node, "L"), [])), len(sides.get((node, "R"), [])))
        h = HEAD + nslots * SLOT + 14 * len(notes) + 10
        lv.setdefault("notes", {})[node] = notes
        sz[node] = (math.ceil(max(w, 168)), math.ceil(h), name, module, l3, l4, lab)
    colw = [0] * ncol
    rowh = [0] * nrow
    for node, (c, r) in pos.items():
        colw[c] = max(colw[c], sz[node][0])
        rowh[r] = max(rowh[r], sz[node][1])

    # track counts per gutter
    vt = {g: [] for g in range(ncol + 1)}
    ht = {h: [] for h in range(nrow + 1)}
    for i, r in enumerate(routes):
        vt[r["ga"]].append(i)
        if r["kind"] == "bus" and r["gb"] != r["ga"]:
            vt[r["gb"]].append(i)
        if "h" in r:
            ht[r["h"]].append(i)
    FLAGW = 0
    for name, fl in lv["flags"].items():
        FLAGW = max(FLAGW, tw(name, 10) + 26)
    gw = {g: 34 + PITCH * len(vt[g]) for g in vt}
    gh = {h: 30 + HPITCH * len(ht[h]) for h in ht}
    left_lab = max([tw(compress(r["f"]["ports"], 26) + f" /{sum(r['f']['ports'].values())}", 10) for r in routes if r["kind"] == "in"] + [0])
    right_lab = max([tw(compress(r["f"]["ports"], 26) + f" /{sum(r['f']['ports'].values())}", 10) for r in routes if r["kind"] == "out"] + [0])
    pad_l = max(left_lab + 24, FLAGW + 16, 60)
    pad_r = max(right_lab + 24, 60)
    # gutter x positions (start of gutter g), column x
    gx, cx = {}, {}
    x = pad_l
    for g in range(ncol + 1):
        gx[g] = x
        x += gw[g]
        if g < ncol:
            cx[g] = x
            x += colw[g]
    width = x + pad_r
    if width < lv.get("min_w", 0):
        grow = lv["min_w"] - width
        for g in gx:
            gx[g] += grow / 2
        for c in cx:
            cx[c] += grow / 2
        width = lv["min_w"]
    nff = sum(1 for f in lv["flags"].values() if f["src"][0] == "FRAME")
    gy, ry = {}, {}
    y = 40 + 16 * nff
    for h in range(nrow + 1):
        gy[h] = y
        y += gh[h]
        if h < nrow:
            ry[h] = y
            y += rowh[h]
    height = y + 12
    boxes = {}
    for node, (c, r) in pos.items():
        w, h = sz[node][0], sz[node][1]
        bx = cx[c] + (colw[c] - w) / 2
        boxes[node] = (bx, ry[r], w, h)

    # attach points: sort each side's routes by where they head, to avoid crossings
    def target_y(i, node):
        r = routes[i]
        if r["kind"] == "bus":
            other = r["b"] if r["a"] == node else r["a"]
            bx, by, bw, bh = boxes[other]
            return by + bh / 2
        if "h" in r:
            return gy[r["h"]]
        return boxes[node][1] + boxes[node][3] / 2
    attach = {}
    for (node, s), ids in sides.items():
        bx, by, bw, bh = boxes[node]
        ids = sorted(ids, key=lambda i: (target_y(i, node), i))
        for k, i in enumerate(ids):
            ax = bx if s == "L" else bx + bw
            attach[i, node] = (ax, by + HEAD - 4 + k * SLOT, s)

    # assign tracks: within a gutter, order by the y the route starts
    track = {}
    for g, ids in vt.items():
        order = sorted(ids, key=lambda i: (min(attach[i, routes[i]["a"]][1], attach[i, routes[i]["b"]][1]) if routes[i]["kind"] == "bus" else attach[i, routes[i]["a"]][1], i))
        for k, i in enumerate(order):
            track["v", g, i] = gx[g] + 17 + PITCH * k
    for h, ids in ht.items():
        for k, i in enumerate(sorted(ids)):
            track["h", h, i] = gy[h] + 15 + HPITCH * k

    paths = []
    for i, r in enumerate(routes):
        ax, ay, _ = attach[i, r["a"]]
        xa = track["v", r["ga"], i]
        if r["kind"] == "bus":
            bx_, by_, _ = attach[i, r["b"]]
            xb = track["v", r["gb"], i]
            if r["ga"] == r["gb"]:
                pts = [(ax, ay), (xa, ay), (xa, by_), (bx_, by_)]
            else:
                yh = track["h", r["h"], i]
                pts = [(ax, ay), (xa, ay), (xa, yh), (xb, yh), (xb, by_), (bx_, by_)]
        elif r["kind"] == "in":
            if "h" in r:
                yh = track["h", r["h"], i]
                pts = [(0, yh), (xa, yh), (xa, ay), (ax, ay)]
            else:
                pts = [(0, ay), (ax, ay)]
        else:
            if "h" in r:
                yh = track["h", r["h"], i]
                pts = [(ax, ay), (xa, ay), (xa, yh), (width, yh)]
            else:
                pts = [(ax, ay), (width, ay)]
        paths.append(simplify(pts))
    lv.update({"routes": routes, "paths": paths, "boxes": boxes, "sz": sz, "w": width, "h": height,
               "attach": attach})
    return lv


def simplify(pts):
    out = [pts[0]]
    for p in pts[1:]:
        if p != out[-1]:
            out.append(p)
    i = 1
    while i < len(out) - 1:
        a, b, c = out[i - 1], out[i], out[i + 1]
        if (a[0] == b[0] == c[0]) or (a[1] == b[1] == c[1]):
            out.pop(i)
        else:
            i += 1
    return out


# ------------------------------------------------------------------ drawing
class Doc:
    def __init__(self):
        self.parts = []

    def add(self, s):
        self.parts.append(s)

    def text(self, x, y, s, cls="t", anchor="start", size=None):
        st = f' font-size="{size}"' if size else ""
        a = "" if anchor == "start" else f' text-anchor="{anchor}"'
        self.add(f'<text class="{cls}" x="{x:.1f}" y="{y:.1f}"{a}{st}>{esc(s)}</text>')


def P(pts):
    return "M" + " L".join(f"{x:.1f} {y:.1f}" for x, y in pts)


def draw_view(d, lv, ox, oy, letter, title, blocks, area, letters, view_id):
    W, H = lv["w"], lv["h"]
    parent = lv["parent"]
    pb = blocks[parent]
    d.add(f'<g class="view" id="{view_id}" transform="translate({ox:.1f} {oy:.1f})">')
    # frame
    d.add(f'<rect class="frame" x="0" y="0" width="{W:.1f}" height="{H:.1f}"/>')
    if lv.get("frame_key"):
        a_ = area.get(pb["module"])
        d.add(f'<g class="blk vf" data-key="{esc(parent)}" data-area="{fnum(a_) if a_ is not None else "-"}" data-ff="{pb["ff_bits"]}" tabindex="0" role="button" aria-label="{esc(short(parent))}, {esc(pb["module"])}, the view frame">'
              f'<title>{esc(short(parent))} ({esc(pb["module"])}): {esc(pb["title"])}</title>')
    d.add(f'<rect class="frame-tab" x="0" y="0" width="{W:.1f}" height="30"/>')
    d.add('<g class="balloon"><circle cx="18" cy="15" r="11"/>')
    d.text(18, 19.5, letter, "bl", "middle")
    d.add("</g>")
    d.text(38, 20, title, "vt")
    if lv.get("frame_key"):
        d.add("</g>")
    right = f"{pb['module']} · {pb['file']}:{pb['line']}"
    d.text(W - 12, 20, right, "dim", "end")
    # buses first (under boxes)
    for i, (r, pts) in enumerate(zip(lv["routes"], lv["paths"])):
        if r["kind"] == "bus":
            bus = r["bus"]
            bits = sum(bus["bits"].values())
            key = f'{view_id}:{r["a"]}|{r["b"]}'
            nets = ", ".join(sorted(bus["nets"]))
            ka, kb = sorted([r["a"], r["b"]])
            d.add(f'<g class="bus" data-a="{esc(ka)}" data-b="{esc(kb)}" data-bits="{bits}" data-nets="{esc(nets)}">')
            d.add(f'<title>{esc(short(r["a"]) if not r["a"].endswith("#own") else "own logic")} ↔ {esc(short(r["b"]) if not r["b"].endswith("#own") else "own logic")}: {bits} bits ({esc(nets)})</title>')
            d.add(f'<path class="w{" wb" if bits > 1 else ""}" d="{P(pts)}"/>')
            # arrowheads at each receiving end
            for (src, dst) in sorted(bus["dir"]):
                end = pts[-1] if dst == r["b"] else pts[0]
                prev = pts[-2] if dst == r["b"] else pts[1]
                d.add(arrow(end, prev))
            # slash + width on the first horizontal stub
            segs = [(abs(b_[0] - a_[0]), a_, b_) for a_, b_ in zip(pts, pts[1:]) if a_[1] == b_[1]]
            _, (x1, y1), (x2, y2) = max(segs, key=lambda t: (t[0], -t[1][1])) if segs else (0, pts[0], pts[1])
            mx = x1 + (x2 - x1) * 0.5
            if bits > 1:
                d.add(f'<path class="sl" d="M{mx - 4:.1f} {y1 + 5:.1f} L{mx + 4:.1f} {y1 - 5:.1f}"/>')
                d.text(mx, y1 - 7, str(bits), "bw", "middle")
            d.add("</g>")
        else:
            f = r["f"]
            bits = sum(f["ports"].values())
            lab = compress(f["ports"], 26)
            d.add(f'<g class="bus port" data-a="{esc(r["a"])}" data-b="FRAME" data-bits="{bits}" data-nets="{esc(", ".join(sorted(f["nets"])))}">')
            d.add(f'<title>{esc(", ".join(sorted(f["ports"])))} ({bits} bits) {"from" if r["kind"] == "in" else "to"} the {esc(pb["module"])} ports</title>')
            inf = f.get("inferred", set()) == set(f["ports"])
            d.add(f'<path class="w{" wb" if bits > 1 else ""}{" inf" if inf else ""}" d="{P(pts)}"/>')
            if r["kind"] == "in":
                d.add(arrow(pts[-1], pts[-2]))
                x0, y0 = pts[0]
                d.add(f'<rect class="pt" x="-5" y="{y0 - 5:.1f}" width="10" height="10"/>')
                d.text(10, y0 - 6, f"{lab} /{bits}", "pl")
            else:
                d.add(arrow(pts[-1], pts[-2]))
                x0, y0 = pts[-1]
                d.add(f'<rect class="pt" x="{W - 5:.1f}" y="{y0 - 5:.1f}" width="10" height="10"/>')
                d.text(W - 10, y0 - 6, f"{lab} /{bits}", "pl", "end")
            d.add("</g>")
    # flags: at the frame, and on each load box
    fy = 44
    lv["flag_y"] = {}
    for name in sorted(lv["flags"]):
        fl = lv["flags"][name]
        src = fl["src"]
        if src[0] == "FRAME":
            d.add(f'<rect class="pt" x="-5" y="{fy - 5}" width="10" height="10"/>')
            d.add(flag(10, fy, name, "edge"))
            lv["flag_y"][src[1]] = fy
            fy += 16
    # boxes
    for node in lv["nodes"]:
        bx, by, bw, bh = lv["boxes"][node]
        w, h, name, module, l3, l4, lab = lv["sz"][node]
        is_self = node == lv["self"]
        b = blocks[parent] if is_self else blocks[node]
        hier = (not is_self) and node in letters
        modes_only = (not is_self) and "tile" not in b["builds"]
        cls = "blk" + (" self" if is_self else "") + (" hier" if hier else "") + (" modes" if modes_only else "") + f" cat-{b['category']}"
        key = node
        jump = f' data-jump="{letters[node][1]}"' if hier else ""
        a_ = area.get(b["module"])
        facts = f' data-area="{fnum(a_) if a_ is not None else "-"}" data-ff="{"-" if is_self else b["ff_bits"]}"'
        d.add(f'<g class="{cls}" data-key="{esc(key)}"{facts} tabindex="0" role="button"{jump} aria-label="{esc(name)}, {esc(module)}, {esc(l3)}">')
        tip = f"{name} ({module}): {b['title']}. {l3}" + (f", {b['ff_bits']} flip-flops" if not is_self else ", this module's own cells outside its submodules")
        d.add(f"<title>{esc(tip)}</title>")
        d.add(f'<rect class="bx" x="{bx:.1f}" y="{by:.1f}" width="{bw:.1f}" height="{bh:.1f}"/>')
        d.add(f'<rect class="band" x="{bx + 1:.1f}" y="{by + 1:.1f}" width="{bw - 2:.1f}" height="5"/>')
        if hier:
            d.add(f'<rect class="bx2" x="{bx + 4:.1f}" y="{by + 4:.1f}" width="{bw - 8:.1f}" height="{bh - 8:.1f}"/>')
        d.text(bx + 12, by + 22, name, "bn")
        d.text(bx + 12, by + 37, module, "bm")
        d.text(bx + 12, by + 52, l3, "ba")
        d.text(bx + 12, by + 66, l4, "bc")
        if hier:
            L = letters[node][0]
            d.add(f'<g class="balloon sm"><circle cx="{bx + bw - 16:.1f}" cy="{by + 18:.1f}" r="9"/>')
            d.text(bx + bw - 16, by + 22, L, "bls", "middle")
            d.add("</g>")
        for (i, s), v in sorted(lab.items()):
            ax, ay, _ = lv["attach"][i, node]
            if s == "L":
                d.text(bx + 8, ay + 3.5, v, "pn")
            else:
                d.text(bx + bw - 8, ay + 3.5, v, "pn", "end")
        yb = by + bh - 10
        for kind, lbl in reversed(lv["notes"][node]):
            if kind == "tie":
                d.add(tie(bx + 14, yb - 3))
            else:
                d.add(f'<circle class="open" cx="{bx + 14:.1f}" cy="{yb - 3.5:.1f}" r="3.2"/>')
            d.text(bx + 24, yb, lbl, "pn")
            yb -= 14
        # flags on the box top edge
        fx = bx + 12
        for name_ in sorted(lv["flags"]):
            fl = lv["flags"][name_]
            if node in fl["loads"] or fl["src"][0] == node:
                d.add(flag(fx, by - 7, name_, "load"))
                fx += tw(name_, 9.5) + 24
        d.add("</g>")
    # frame-level ties and open ports
    notes = []
    if lv["frame_open"]:
        notes.append("open at this level: " + compress(lv["frame_open"], 60))
    if lv["ties"].get("FRAME"):
        notes.append("outputs tied: " + compress(lv["ties"]["FRAME"].keys(), 40))
    y = H - 8
    for s in notes:
        d.text(W - 12, y, s, "dim", "end")
        y -= 13
    d.add("</g>")


def arrow(end, prev):
    (x, y), (px, py) = end, prev
    if abs(px - x) >= abs(py - y):
        s = 1 if px < x else -1
        return f'<path class="ah" d="M{x:.1f} {y:.1f} L{x - 7 * s:.1f} {y - 3.5:.1f} L{x - 7 * s:.1f} {y + 3.5:.1f} Z"/>'
    s = 1 if py < y else -1
    return f'<path class="ah" d="M{x:.1f} {y:.1f} L{x - 3.5:.1f} {y - 7 * s:.1f} L{x + 3.5:.1f} {y - 7 * s:.1f} Z"/>'


def flag(x, y, name, kind):
    w = tw(name, 9.5) + 14
    return (f'<g class="flag {kind}"><path d="M{x:.1f} {y - 6:.1f} H{x + w:.1f} L{x + w + 6:.1f} {y:.1f} L{x + w:.1f} {y + 6:.1f} H{x:.1f} Z"/>'
            f'<text class="fl" x="{x + 6:.1f}" y="{y + 3.3:.1f}">{esc(name)}</text></g>')


def tie(x, y):
    return (f'<path class="tie" d="M{x:.1f} {y - 6:.1f} V{y:.1f} M{x - 6:.1f} {y:.1f} H{x + 6:.1f} '
            f'M{x - 4:.1f} {y + 2.5:.1f} H{x + 4:.1f} M{x - 2:.1f} {y + 5:.1f} H{x + 2:.1f}"/>')


def squarify(items, x, y, w, h):
    """Bruls et al. squarified treemap; items sorted largest first."""
    out = []
    items = [it for it in items if it[1] > 0]
    total = sum(v for _, v in items)
    if not items:
        return out
    scale = w * h / total
    rest = [(k, v * scale) for k, v in items]

    def worst(row, side):
        s = sum(v for _, v in row)
        return max(max(side * side * v / (s * s), s * s / (side * side * v)) for _, v in row)

    while rest:
        side = min(w, h)
        row = [rest.pop(0)]
        while rest and worst(row + [rest[0]], side) <= worst(row, side):
            row.append(rest.pop(0))
        s = sum(v for _, v in row)
        if w >= h:
            cw = s / h
            yy = y
            for k, v in row:
                out.append((k, x, yy, cw, v / cw))
                yy += v / cw
            x += cw
            w -= cw
        else:
            ch = s / w
            xx = x
            for k, v in row:
                out.append((k, xx, y, v / ch, ch))
                xx += v / ch
            y += ch
            h -= ch
    return out


def draw_area(d, model, site, ox, oy, maxw):
    """Measured own-cell area of every tile-build module, packed in the die outline."""
    blocks, area = model["blocks"], model["area"]
    die = site["die_um"]
    items = []
    for p, b in sorted(blocks.items()):
        if "tile" in b["builds"] and area.get(b["module"], 0) > 0:
            items.append((p, area[b["module"]]))
    items.sort(key=lambda kv: (-kv[1], kv[0]))
    total = sum(v for _, v in items)
    s = (maxw - 60) / die[0]                    # px per µm
    dw, dh = die[0] * s, die[1] * s
    if dh > 360:
        s = 360 / die[1]
        dw, dh = die[0] * s, die[1] * s
    side = math.sqrt(total) * s
    # pack the cells into a rectangle of the die's aspect ratio, same scale
    rw = math.sqrt(total * die[0] / die[1]) * s
    rh = total * s * s / rw
    W = max(dw + 120, 300)
    H = dh + 150 + 14 * len(wrap('measured: ' + model_area_label(model) + '. Cells packed by size, not where the placer put them.', int((max(dw + 120, 300) - 50) / (CW * 10))))
    d.add(f'<g class="view area" id="v-area" transform="translate({ox:.1f} {oy:.1f})">')
    d.add(f'<rect class="frame" x="0" y="0" width="{W:.1f}" height="{H:.1f}"/>')
    d.add(f'<rect class="frame-tab" x="0" y="0" width="{W:.1f}" height="30"/>')
    d.add('<g class="balloon"><circle cx="18" cy="15" r="11"/>')
    d.text(18, 19.5, "A", "bl", "middle")
    d.add("</g>")
    d.text(38, 20, "AREA, TO SCALE", "vt")
    X0, Y0 = 30, 62
    d.add(f'<rect class="die" x="{X0:.1f}" y="{Y0:.1f}" width="{dw:.1f}" height="{dh:.1f}"/>')
    cx0, cy0 = X0 + (dw - rw) / 2, Y0 + (dh - rh) / 2
    for k, x, y, w, h in squarify(items, cx0, cy0, rw, rh):
        b = blocks[k]
        lab = short(k)
        d.add(f'<g class="cell cat-{b["category"]}" data-key="{esc(k)}"><title>{esc(lab)} ({esc(b["module"])}): {fnum(area[b["module"]])} µm² own cells</title>')
        d.add(f'<rect x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{h:.1f}"/>')
        if w > tw(lab, 9) + 6 and h > 13:
            d.text(x + 3, y + 11, lab, "cl")
        d.add("</g>")
    # dimension lines on the die: width above, height at the right
    d.add(dim_h(X0, X0 + dw, Y0 - 14, f"{die[0]:g} µm"))
    d.add(dim_v(X0 + dw + 14, Y0, Y0 + dh, f"{die[1]:g} µm"))
    # scale bar: 50 µm
    bar = 50 * s
    yb = Y0 + dh + 26
    d.add(f'<path class="sb" d="M{X0:.1f} {yb:.1f} H{X0 + bar:.1f} M{X0:.1f} {yb - 4:.1f} V{yb + 4:.1f} M{X0 + bar:.1f} {yb - 4:.1f} V{yb + 4:.1f}"/>')
    d.text(X0 + bar + 8, yb + 4, "50 µm", "dim")
    pct = 100 * total / (die[0] * die[1])
    d.text(X0, yb + 24, f"cells {fnum(total)} µm² of {fnum(die[0] * die[1])} µm² die = {pct:.1f}%", "ba")
    lines = wrap("measured: " + model_area_label(model) + ". Cells packed by size, not where the placer put them.", int((W - 50) / (CW * 10)))
    for k, ln in enumerate(lines):
        d.text(X0, yb + 40 + 14 * k, ln, "dim")
    d.add("</g>")
    return W, H, total


def wrap(text, n):
    out, cur = [], ""
    for wd in text.split(" "):
        if cur and len(cur) + 1 + len(wd) > n:
            out.append(cur)
            cur = wd
        else:
            cur = (cur + " " + wd).strip()
    if cur:
        out.append(cur)
    return out


def model_area_label(model):
    return model["area_label"]


def dim_h(x1, x2, y, label):
    m = (x1 + x2) / 2
    w = tw(label, 10) + 10
    return (f'<g class="dimn"><path d="M{x1:.1f} {y - 5:.1f} V{y + 9:.1f} M{x2:.1f} {y - 5:.1f} V{y + 9:.1f} '
            f'M{x1:.1f} {y:.1f} H{m - w / 2:.1f} M{m + w / 2:.1f} {y:.1f} H{x2:.1f}"/>'
            f'{arrow((x1, y), (x1 + 10, y))}{arrow((x2, y), (x2 - 10, y))}'
            f'<text class="dimt" x="{m:.1f}" y="{y + 3.5:.1f}" text-anchor="middle">{esc(label)}</text></g>')


def dim_v(x, y1, y2, label):
    m = (y1 + y2) / 2
    return (f'<g class="dimn"><path d="M{x - 9:.1f} {y1:.1f} H{x + 5:.1f} M{x - 9:.1f} {y2:.1f} H{x + 5:.1f} M{x:.1f} {y1:.1f} V{y2:.1f}"/>'
            f'{arrow((x, y1), (x, y1 + 10))}{arrow((x, y2), (x, y2 - 10))}'
            f'<text class="dimt" x="{x + 8:.1f}" y="{m + 3.5:.1f}">{esc(label)}</text></g>')


def pad_groups(atlas):
    """The Tiny Tapeout pins as pad groups: (group, side, [(pin, function)], wrapper ports)."""
    top = next(b for b in atlas["blocks"] if b["path"] == atlas["top"])
    pins = atlas["pins"]
    ports = {q["name"]: q for q in top["ports"]}
    groups = []
    def bus(prefix, pin):
        return [(f"{pin}[{i}]", pins.get(f"{pin}[{i}]", "")) for i in range(8)]
    if "ui_in" in ports:
        groups.append(("ui_in", "L", bus("ui_in", "ui"), ["ui_in"]))
    for name in ("clk", "rst_n", "ena"):
        if name in ports:
            groups.append((name, "L", [(name, top["port_notes"].get(name, "").split("] ", 1)[-1])], [name]))
    if "uo_out" in ports:
        groups.append(("uo_out", "R", bus("uo_out", "uo"), ["uo_out"]))
    if "uio_in" in ports:
        groups.append(("uio", "R", bus("uio", "uio"), [p_ for p_ in ("uio_in", "uio_out", "uio_oe") if p_ in ports]))
    return groups


def frame_ys(lv):
    """Where each port of a view's module meets its frame: {port: [(x, y), ...]}."""
    out = {}
    for r, pts in zip(lv["routes"], lv["paths"]):
        if r["kind"] == "in":
            for p_ in r["f"]["ports"]:
                out.setdefault(p_, []).append(pts[0])
        elif r["kind"] == "out":
            for p_ in r["f"]["ports"]:
                out.setdefault(p_, []).append(pts[-1])
    for p_, y in lv.get("flag_y", {}).items():
        out.setdefault(p_, []).append((0, y))
    return out


def draw_wrapper(body, model, atlas, v1x, v1y, first, padw):
    """The pads, and the wrapper's nets from the pads to the first view's frame."""
    blocks, area = model["blocks"], model["area"]
    top = atlas["top"]
    wb = blocks[top]
    wrap = model["wrapper"]
    W1, H1 = first["w"], first["h"]
    fy = frame_ys(first)
    groups = pad_groups(atlas)
    # wrapper nets: wrapper port <-> first-view port
    links = []          # (wrapper port, soc port, bits, direction "in"/"out", net)
    for n in wrap["nets"]:
        dbl = {d["block"] for d in n["drivers"]}
        if len(dbl) != 1:
            continue
        d0 = n["drivers"][0]
        for l in n["loads"]:
            if d0["block"] == top and l["block"] != top:
                links.append((d0["port"], l["port"], l["bits"], "in", n["net"]))
            elif d0["block"] != top and l["block"] == top:
                links.append((l["port"], d0["port"], l["bits"], "out", n["net"]))
    X0, Y0 = v1x - padw, v1y - 40
    WW, HH = W1 + 2 * padw, H1 + 120
    body.add(f'<g class="wrap" data-key="{esc(top)}">')
    body.add(f'<rect class="wrapr" x="{X0:.1f}" y="{Y0:.1f}" width="{WW:.1f}" height="{HH:.1f}"/>')
    body.text(X0 + 12, Y0 + 18, f"{top} · {wb['title'].lower()} · {fnum(area.get(wb['module'], 0))} µm² own cells", "dim")
    stages = "; ".join(wb.get("stages", []))
    if stages:
        body.text(X0 + 12, Y0 + HH - 10, "wrapper own logic: " + stages, "dim")
    pad_xy = {}
    yl = yr = v1y + 6
    for g, side, pins_, wports in groups:
        y = yl if side == "L" else yr
        y0 = y
        nb = sum(1 for g_, s_, _, _ in groups if s_ == side)
        x = (v1x - 50 - 12 * nb) if side == "L" else (v1x + W1 + 50 + 12 * nb)
        for pin, fn in pins_:
            lab = f"{pin}  {fn}" if fn else pin
            if len(lab) > 44:
                lab = lab[:43] + "…"
            body.add(f'<g class="padg"><title>{esc(pin)}: {esc(fn)}</title><rect class="pad" x="{x - 6:.1f}" y="{y - 6:.1f}" width="12" height="12"/></g>')
            if side == "L":
                body.text(x - 12, y + 3.5, lab, "pd", "end")
            else:
                body.text(x + 12, y + 3.5, lab, "pd")
            pad_xy.setdefault(g, []).append((x, y))
            y += 15
        if len(pins_) > 1:
            body.text(x + (6 if side == "L" else -6), y0 - 12, g if g != "uio" else "uio[7:0]  (in, out, output enable)", "pl", "end" if side == "L" else "start")
        y += 16
        if side == "L":
            yl = y + 8
        else:
            yr = y + 8
    # bars: one per pad group, just outside the frame, carrying the group's nets to the frame
    used = {}
    kL = kR = 0
    bottom = v1y + H1 + 22
    for g, side, pins_, wports in groups:
        mine = [lk for lk in links if lk[0] in wports]
        pts = pad_xy[g]
        if not mine:
            for x, y in pts:
                body.add(f'<circle class="open" cx="{x + (14 if side == "L" else -14):.1f}" cy="{y:.1f}" r="3"/>' if False else "")
            continue
        if side == "L":
            bxx = v1x - 22 - 12 * kL
            kL += 1
        else:
            bxx = v1x + W1 + 22 + 12 * kR
            kR += 1
        # pins that carry no net of the wrapper here keep an open end
        body.add(f'<g class="bus pads" data-a="{esc(top)}" data-b="{esc(g)}" data-bits="{sum(lk[2] for lk in mine)}" data-nets="{esc(", ".join(sorted({lk[4] for lk in mine})))}">')
        arrows = {"in": "\u2192", "out": "\u2190"}
        tip = ", ".join(f"{lk[0]} {arrows[lk[3]]} {lk[1]} ({lk[2]} b)" for lk in mine)
        body.add(f'<title>{esc(g)}: {esc(tip)}</title>')
        ys = [y for _, y in pts]
        targets = []
        for wp, sp, bits, dr, net in mine:
            for (fx, fyy) in fy.get(sp, []):
                targets.append((fyy, fx, bits, dr, sp))
        lab_x = None
        for x, y in pts:
            xs = x + 6 if side == "L" else x - 6
            body.add(f'<path class="w" d="M{xs:.1f} {y:.1f} H{bxx:.1f}"/>')
            body.add(f'<circle class="dot" cx="{bxx:.1f}" cy="{y:.1f}" r="2"/>')
        cross = []
        for fyy, fx, bits, dr, sp in sorted(targets):
            same = (side == "L" and fx == 0) or (side == "R" and fx > 0)
            if same:
                x_end = v1x + fx
                body.add(f'<path class="w{" wb" if bits > 1 else ""}" d="M{bxx:.1f} {fyy + v1y:.1f} H{x_end:.1f}"/>')
                body.add(arrow((x_end, fyy + v1y), (bxx, fyy + v1y)) if dr == "in" else arrow((bxx, fyy + v1y), (x_end, fyy + v1y)))
                ys.append(fyy + v1y)
                m = (bxx + x_end) / 2
                if bits > 1 and abs(x_end - bxx) >= 40:
                    body.add(f'<path class="sl" d="M{m - 4:.1f} {fyy + v1y + 5:.1f} L{m + 4:.1f} {fyy + v1y - 5:.1f}"/>')
                    body.text(m, fyy + v1y - 7, str(bits), "bw", "middle")
            else:
                cross.append((fyy, fx, bits, dr, sp))
        if cross:
            # pins on one side, port on the other: under the view
            yb = bottom + 10 * len(used)
            used[g] = yb
            ys.append(yb)
            for fyy, fx, bits, dr, sp in cross:
                x_far = v1x - 22 - 12 * (kL + 1) if side == "R" else v1x + W1 + 22 + 12 * (kR + 1)
                x_end = v1x + fx
                body.add(f'<path class="w{" wb" if bits > 1 else ""}" d="M{bxx:.1f} {yb:.1f} H{x_far:.1f} V{fyy + v1y:.1f} H{x_end:.1f}"/>')
                body.add(arrow((x_end, fyy + v1y), (x_far, fyy + v1y)) if dr == "in" else arrow((bxx, yb), (x_far, yb)))
                if bits > 1:
                    m = (bxx + x_far) / 2
                    body.add(f'<path class="sl" d="M{m - 4:.1f} {yb + 5:.1f} L{m + 4:.1f} {yb - 5:.1f}"/>')
                    body.text(m, yb - 7, f"{bits} · {sp}", "bw", "middle")
        body.add(f'<path class="w wb" d="M{bxx:.1f} {min(ys):.1f} V{max(ys):.1f}"/>')
        body.add("</g>")
    body.add("</g>")
    return WW, HH


def sheet(atlas, site, font_b64, for_page=False):
    model = build_model(atlas)
    model["area_label"] = f'{atlas["area"]["tool"]}, {atlas["area"]["library"]}, per module before placement'
    blocks, area, kids = model["blocks"], model["area"], model["kids"]
    views = model["views"]
    letters = {}
    for k, lv in enumerate(views):
        letters[lv["parent"]] = (chr(ord("B") + k), f"v-{k + 1}")
    top = atlas["top"]
    first = views[0]
    first["frame_key"] = True
    titles = {}
    for k, lv in enumerate(views):
        L = letters[lv["parent"]][0]
        pb = blocks[lv["parent"]]
        if k == 0:
            t = f"VIEW {L}  {short(lv['parent'])} · {pb['title'].upper()}, INSIDE THE {len(atlas['pins'])} TINY TAPEOUT PINS"
        else:
            t = f"DETAIL {L}  {short(lv['parent'])} · {pb['title'].upper()}"
        titles[lv["parent"]] = t
        lv["min_w"] = tw(t, 12.5, 0.1) + tw(f"{pb['module']} · {pb['file']}:{pb['line']}", 10) + 90
        layout_view(lv, blocks, area, kids)
    chip = site["chip"]
    clock = info_clock()
    d = Doc()
    M = 28                                   # sheet margin
    padw = 0
    for g, side, pins_, wports in pad_groups(atlas):
        for pin, fn in pins_:
            padw = max(padw, tw((f"{pin}  {fn}")[:44], 9.5))
    padw = padw + 130
    v1x = M + 30 + padw
    v1y = M + 130
    body = Doc()
    draw_view(body, first, v1x, v1y, letters[first["parent"]][0], titles[first["parent"]], blocks, area, letters, letters[first["parent"]][1])
    WW, HH = draw_wrapper(body, model, atlas, v1x, v1y, first, padw)
    colx = v1x - padw + WW + 40
    leg_w = 470
    colw = max(leg_w, 420)
    # details below, in rows no wider than the view above
    dets = views[1:]
    row_w = max(colx - M - 30, 900)
    dx, dy, rowh = M + 30, v1y - 40 + HH + 50, 0
    placed = []
    for lv in dets:
        if dx + lv["w"] > M + 30 + row_w and dx > M + 30:
            dx = M + 30
            dy += rowh + 46
            rowh = 0
        placed.append((lv, dx, dy))
        dx += lv["w"] + 46
        rowh = max(rowh, lv["h"])
    det_bottom = dy + rowh
    width = colx + colw + M + 30
    for lv, x, y in placed:
        L, vid = letters[lv["parent"]]
        draw_view(body, lv, x, y, L, titles[lv["parent"]], blocks, area, letters, vid)

    aw, ah, total = draw_area(body, model, site, colx, v1y - 40, colw)
    # legend
    ly = v1y - 40 + ah + 30
    lh = legend(body, colx, ly, colw)
    # title block
    tby = max(det_bottom + 40, ly + lh + 30)
    tbw = colw
    tbh = 236
    tff = sum(b["ff_bits"] for b in blocks.values() if "tile" in b["builds"])
    nblk = len(blocks)
    nnet = len(atlas["nets"])
    src_hash = hashlib.sha256(json.dumps(atlas, sort_keys=True).encode()).hexdigest()[:12]
    rows = [
        ("PROJECT", chip),
        ("DRAWING", "FULL-DESIGN BLOCK SCHEMATIC"),
        ("TOP", top),
        ("TILES", f"{atlas['tiles']} · die {site['die_um'][0]:g} × {site['die_um'][1]:g} µm"),
        ("CLOCK", f"{clock / 1e6:g} MHz target (info.yaml)" if clock else "see info.yaml"),
        ("CELLS", f"{fnum(total)} µm² measured · {tff} flip-flop bits"),
        ("CONTENT", f"{nblk} blocks · {nnet} nets from the atlas"),
        ("SOURCE", f"atlas.json sha256 {src_hash}"),
        ("SCALE", "view A to scale; schematics not to scale"),
    ]
    sheet_h = max(tby + tbh, det_bottom) + M + 26
    tbx = width - M - 26 - tbw
    tby = sheet_h - M - 26 - tbh
    body.add(f'<g class="tblock" transform="translate({tbx:.1f} {tby:.1f})">')
    body.add(f'<rect class="frame" x="0" y="0" width="{tbw}" height="{tbh}"/>')
    body.text(14, 30, chip.upper(), "tt")
    body.text(tbw - 14, 30, "SHEET 1 / 1", "dim", "end")
    body.add(f'<path class="rule" d="M0 42 H{tbw}"/>')
    y = 60
    for k, v in rows:
        body.text(14, y, k, "tk")
        body.text(96, y, v, "tv")
        body.add(f'<path class="rule thin" d="M0 {y + 6} H{tbw}"/>')
        y += 17
    body.text(14, tbh - 10, "GENERATED BY docs/tools/blueprint.py · DO NOT EDIT", "dim")
    body.add("</g>")

    # ---- the sheet itself
    width = math.ceil(width)
    sheet_h = math.ceil(sheet_h)
    d.add(f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {sheet_h}" width="{width}" height="{sheet_h}" role="img" aria-labelledby="bp-title bp-desc" class="bp">')
    d.add(f'<title id="bp-title">{esc(chip)} blueprint: the full design, block by block</title>')
    desc = (f"A blueprint-style sheet of {chip} ({top}), drawn by docs/tools/blueprint.py from the atlas Yosys builds "
            f"from the submitted RTL. View {letters[first['parent']][0]} shows {short(first['parent'])} inside the Tiny Tapeout pins; "
            + "; ".join(f"detail {letters[lv['parent']][0]} shows {short(lv['parent'])}" for lv in dets)
            + f". View A packs the measured cell area, {fnum(total)} square micrometres, inside the {site['die_um'][0]:g} by {site['die_um'][1]:g} micrometre die at scale.")
    d.add(f'<desc id="bp-desc">{esc(desc)}</desc>')
    d.add("<style>" + css(font_b64, for_page) + "</style>")
    d.add('<defs><pattern id="g-minor" width="10" height="10" patternUnits="userSpaceOnUse"><path d="M10 0 H0 V10" class="gmin"/></pattern>'
          '<pattern id="g-major" width="50" height="50" patternUnits="userSpaceOnUse"><rect width="50" height="50" fill="url(#g-minor)"/><path d="M50 0 H0 V50" class="gmaj"/></pattern></defs>')
    d.add(f'<rect class="paper" width="{width}" height="{sheet_h}"/>')
    d.add(f'<rect width="{width}" height="{sheet_h}" fill="url(#g-major)"/>')
    # border with zone marks
    bx0, by0, bx1, by1 = M, M, width - M, sheet_h - M
    d.add(f'<rect class="border" x="{bx0}" y="{by0}" width="{bx1 - bx0}" height="{by1 - by0}"/>')
    d.add(f'<rect class="border2" x="{bx0 + 14}" y="{by0 + 14}" width="{bx1 - bx0 - 28}" height="{by1 - by0 - 28}"/>')
    nz = max(4, round((bx1 - bx0) / 220))
    for i in range(nz + 1):
        x = bx0 + 14 + (bx1 - bx0 - 28) * i / nz
        d.add(f'<path class="zone" d="M{x:.1f} {by0} V{by0 + 14} M{x:.1f} {by1 - 14} V{by1}"/>')
        if i < nz:
            xm = x + (bx1 - bx0 - 28) / nz / 2
            d.text(xm, by0 + 10.5, str(i + 1), "zn", "middle")
            d.text(xm, by1 - 3.5, str(i + 1), "zn", "middle")
    nzr = max(3, round((by1 - by0) / 220))
    for i in range(nzr + 1):
        y = by0 + 14 + (by1 - by0 - 28) * i / nzr
        d.add(f'<path class="zone" d="M{bx0} {y:.1f} H{bx0 + 14} M{bx1 - 14} {y:.1f} H{bx1}"/>')
        if i < nzr:
            ym = y + (by1 - by0 - 28) / nzr / 2 + 3.5
            d.text(bx0 + 7, ym, chr(65 + i), "zn", "middle")
            d.text(bx1 - 7, ym, chr(65 + i), "zn", "middle")
    # corner crop marks
    for (cx, cy, sx, sy) in ((bx0 - 10, by0 - 10, 1, 1), (bx1 + 10, by0 - 10, -1, 1), (bx0 - 10, by1 + 10, 1, -1), (bx1 + 10, by1 + 10, -1, -1)):
        d.add(f'<path class="crop" d="M{cx:.1f} {cy + 14 * sy:.1f} V{cy:.1f} H{cx + 14 * sx:.1f}"/>')
    # header
    d.text(M + 30, M + 52, f"{chip.upper()}", "h1")
    d.text(M + 30 + tw(chip.upper(), 30, 0.14) + 22, M + 52, "BLUEPRINT · THE WHOLE DESIGN, FROM THE ELABORATED RTL", "h2")
    d.add('<g class="draw">' + "".join(body.parts) + "</g>")
    d.add("</svg>")
    return "".join(d.parts), model, (width, sheet_h)


# The atlas's six block categories, one colour each, in the order the legend lists them.
CATS = ["interface", "compute", "memory", "timing", "control", "pins"]
CAT_WORDS = {"interface": "QSPI, UART, GPIO, the host link", "compute": "the processor datapath",
             "memory": "register file, ROM table, event queue", "timing": "the shared timing unit",
             "control": "decode, arbitration, glue", "pins": "the Tiny Tapeout pin wrapper"}
# light paper is #1f5fbf, dark paper #0a1a33: every colour keeps 3:1 or more against both
CAT_LIGHT = {"interface": "#a6e1ff", "compute": "#ffbf99", "memory": "#93f5c8", "timing": "#ffe066",
             "control": "#ffb3da", "pins": "#d2f79a"}
CAT_DARK = {"interface": "#5cc4ff", "compute": "#ff9b66", "memory": "#4fe3a1", "timing": "#ffd23f",
            "control": "#ff85c0", "pins": "#b5ec5c"}


def legend(d, x, y, w):
    items = [
        ("box", "block: instance, module, measured own-cell area, flip-flops"),
        ("hier", "has submodules: the balloon names its detail"),
        ("self", "own logic: the module's cells outside its submodules"),
        ("modes", "FPGA / full-chip build only (not in the tile)"),
        ("bus", "bus: slash and number give its width in bits"),
        ("flag", "global net (clk, rst), drawn as flags"),
        ("tie", "input tied to 0"),
        ("inf", "output driven by the module's own logic"),
        ("open", "no net in the atlas at this level (own logic, or unused)"),
        ("port", "port of the module the view shows"),
    ] + [("cat", c) for c in CATS]
    h = 44 + 20 * len(items)
    d.add(f'<g class="view legend" transform="translate({x:.1f} {y:.1f})">')
    d.add(f'<rect class="frame" x="0" y="0" width="{w}" height="{h}"/>')
    d.add(f'<rect class="frame-tab" x="0" y="0" width="{w}" height="30"/>')
    d.text(14, 20, "LEGEND", "vt")
    yy = 50
    for kind, text in items:
        sx = 16
        if kind in ("box", "hier", "self", "modes"):
            cls = {"box": "bx", "hier": "bx", "self": "bx", "modes": "bx"}[kind]
            g = {"box": "blk", "hier": "blk hier", "self": "blk self", "modes": "blk modes"}[kind]
            d.add(f'<g class="{g}"><rect class="{cls}" x="{sx}" y="{yy - 8}" width="34" height="14"/>' +
                  (f'<rect class="bx2" x="{sx + 3}" y="{yy - 5}" width="28" height="8"/>' if kind == "hier" else "") + "</g>")
        elif kind == "bus":
            d.add(f'<path class="w wb" d="M{sx} {yy} H{sx + 34}"/><path class="sl" d="M{sx + 13} {yy + 5} L{sx + 21} {yy - 5}"/>')
            d.add(f'<text class="bw" x="{sx + 27}" y="{yy - 6}">8</text>')
        elif kind == "flag":
            d.add(flag(sx, yy, "clk", "load"))
        elif kind == "tie":
            d.add(tie(sx + 17, yy + 1))
        elif kind == "inf":
            d.add(f'<path class="w inf" d="M{sx} {yy} H{sx + 34}"/>')
        elif kind == "open":
            d.add(f'<circle class="open" cx="{sx + 17}" cy="{yy}" r="3.2"/>')
        elif kind == "cat":
            d.add(f'<g class="cat-{text}"><rect class="sw" x="{sx}" y="{yy - 7}" width="34" height="12"/></g>')
            text = f"{text}: {CAT_WORDS[text]}"
        elif kind == "port":
            d.add(f'<rect class="pt" x="{sx + 12}" y="{yy - 5}" width="10" height="10"/>')
        d.text(sx + 50, yy + 3.5, text, "lg")
        yy += 20
    d.add("</g>")
    return h


def css(font_b64, for_page):
    font = f"@font-face{{font-family:'BP Mono';src:url(data:font/woff2;base64,{font_b64}) format('woff2');font-weight:300 800}}" if font_b64 else ""
    # Light: a blueprint sheet; dark: the same sheet at night. Both keep white-on-blue
    # contrast above 4.5:1 for text (#ffffff on #0f3268 is 12.5:1; #f2f7ff on #06101f is 17.7:1).
    cl = "".join(f"--c-{k}:{v};" for k, v in CAT_LIGHT.items())
    cd = "".join(f"--c-{k}:{v};" for k, v in CAT_DARK.items())
    theme_light = (cl + "--paper:#0f3268;--ink:#ffffff;--ink2:#e3efff;--grid:#5b93db;--gridA:.16;--gridB:.30;"
                   "--fill:rgba(255,255,255,.07);--fill2:rgba(255,255,255,.16);--hl:#ffd27a;--tab:rgba(255,255,255,.10)")
    theme_dark = (cd + "--paper:#06101f;--ink:#f2f7ff;--ink2:#c3dcf8;--grid:#4f86cf;--gridA:.10;--gridB:.20;"
                  "--fill:rgba(112,178,252,.06);--fill2:rgba(112,178,252,.15);--hl:#ffd27a;--tab:rgba(112,178,252,.10)")
    sel = ":root" if for_page else "svg.bp"
    catcss = "".join(".cat-%s{--cat:var(--c-%s)}" % (k, k) for k in CATS)
    c = f"""{font}
{sel}{{{theme_light}}}
@media (prefers-color-scheme:dark){{{sel}:not([data-theme=light]){{{theme_dark}}}}}
{sel}[data-theme=dark]{{{theme_dark}}}
svg.bp{{font-family:'BP Mono','Atkinson Hyperlegible Mono',ui-monospace,Menlo,Consolas,monospace;background:var(--paper)}}
.paper{{fill:var(--paper)}}
.gmin{{fill:none;stroke:var(--grid);stroke-opacity:var(--gridA);stroke-width:.6}}
.gmaj{{fill:none;stroke:var(--grid);stroke-opacity:var(--gridB);stroke-width:1}}
.border{{fill:none;stroke:var(--ink);stroke-width:2}}
.border2,.zone{{fill:none;stroke:var(--ink);stroke-width:1}}
.crop{{fill:none;stroke:var(--ink);stroke-width:2}}
text{{fill:var(--ink)}}
.zn{{font-size:9px;fill:var(--ink2)}}
.h1{{font-size:30px;font-weight:700;letter-spacing:.14em}}
.h2{{font-size:13px;letter-spacing:.12em;fill:var(--ink2)}}
.frame{{fill:var(--paper);fill-opacity:.55;stroke:var(--ink);stroke-width:1.4}}
.frame-tab{{fill:var(--tab);stroke:var(--ink);stroke-width:1.4}}
.vt{{font-size:12.5px;font-weight:700;letter-spacing:.1em}}
.dim{{font-size:10px;fill:var(--ink2);letter-spacing:.02em}}
.balloon circle{{fill:var(--paper);stroke:var(--ink);stroke-width:1.4}}
.bl{{font-size:13px;font-weight:700}}.bls{{font-size:11px;font-weight:700}}
.bx{{fill:var(--fill);stroke:var(--ink);stroke-width:1.6}}
.bx2{{fill:none;stroke:var(--ink);stroke-width:.8;stroke-opacity:.7}}
.self .bx{{stroke-dasharray:6 4;fill:none}}
.w.inf{{stroke-dasharray:5 3}}
.modes .bx{{stroke-dasharray:10 3 2 3}}
.bn{{font-size:14px;font-weight:700;letter-spacing:.04em}}
.bm{{font-size:10.5px;fill:var(--ink2)}}
.ba{{font-size:10.5px;font-weight:600}}
.bc{{font-size:9.5px;fill:var(--ink2);letter-spacing:.08em}}
.pn{{font-size:9.5px;fill:var(--ink)}}
.w{{fill:none;stroke:var(--ink);stroke-width:1.1;stroke-linejoin:round}}
.wb{{stroke-width:2.2}}
.sl{{stroke:var(--ink);stroke-width:1.2}}
.bw{{font-size:9.5px;font-weight:700}}
.ah{{fill:var(--ink)}}
.pt{{fill:var(--paper);stroke:var(--ink);stroke-width:1.2}}
.pl{{font-size:10px;font-weight:600}}
.flag path{{fill:var(--paper);stroke:var(--ink);stroke-width:1}}
.fl{{font-size:9.5px;font-weight:700}}
.dot{{fill:var(--ink)}}
.tie{{fill:none;stroke:var(--ink);stroke-width:1.2}}
.open{{fill:var(--paper);stroke:var(--ink);stroke-width:1.2}}
.wrapr{{fill:none;stroke:var(--ink);stroke-width:1;stroke-dasharray:2 3}}
.pad{{fill:var(--fill2);stroke:var(--ink);stroke-width:1.1}}
.pd{{font-size:9.5px}}
.brk{{fill:none;stroke:var(--ink2);stroke-width:1}}
.die{{fill:none;stroke:var(--ink);stroke-width:1.6;stroke-dasharray:8 4}}
.cell rect{{fill:var(--cat,var(--fill2));fill-opacity:.32;stroke:var(--cat,var(--ink));stroke-width:.9}}
{catcss}
.blk .bx{{stroke:var(--cat,var(--ink));fill:var(--cat,var(--fill));fill-opacity:.12}}
.blk.self .bx{{fill:none}}
.band{{fill:var(--cat,var(--ink));opacity:.95}}
.blk .bc{{fill:var(--cat,var(--ink2))}}
.sw{{fill:var(--cat);stroke:var(--ink);stroke-width:.8}}
.cl{{font-size:9px}}
.dimn path{{fill:none;stroke:var(--ink2);stroke-width:.9}}.dimn .ah{{fill:var(--ink2)}}
.dimt{{font-size:10px;fill:var(--ink2)}}
.sb{{fill:none;stroke:var(--ink);stroke-width:1.6}}
.lg{{font-size:10.5px}}
.tt{{font-size:22px;font-weight:700;letter-spacing:.16em}}
.tk{{font-size:9.5px;fill:var(--ink2);letter-spacing:.1em}}
.tv{{font-size:10.5px}}
.rule{{stroke:var(--ink);stroke-width:1.2}}.rule.thin{{stroke-width:.5;stroke-opacity:.6}}
@media (prefers-reduced-motion:no-preference){{
.draw .w,.draw .bx,.draw .frame{{stroke-dasharray:var(--len,2400);stroke-dashoffset:var(--len,2400);animation:bp-ink 2.4s cubic-bezier(.3,.6,.2,1) forwards}}
.draw .self .bx{{animation:none;stroke-dashoffset:0;stroke-dasharray:6 4}}
.draw .modes .bx{{animation:none;stroke-dashoffset:0;stroke-dasharray:10 3 2 3}}
.draw .w.inf{{animation:none;stroke-dashoffset:0;stroke-dasharray:5 3}}
.draw text,.draw .ah,.draw .flag,.draw .pad,.draw .cell{{opacity:0;animation:bp-fade .6s 1.1s ease-out forwards}}
@keyframes bp-ink{{to{{stroke-dashoffset:0}}}}
@keyframes bp-fade{{to{{opacity:1}}}}
}}
"""
    if for_page:
        c += """
.blk{cursor:pointer;outline:none}
.blk:hover .bx,.blk:focus-visible .bx,.blk.on .bx{stroke:var(--hl);stroke-width:2.4}
.blk:focus-visible .bx{stroke-width:3}
.blk.on text.bn,.blk:focus-visible text.bn{fill:var(--hl)}
.bus.on .w,.bus.on .sl{stroke:var(--hl)}.bus.on .ah{fill:var(--hl)}.bus.on text{fill:var(--hl)}
.cell.on rect{fill:var(--hl);fill-opacity:.35;stroke:var(--hl)}
.dimmed .bus:not(.on){opacity:.28}
"""
    return re.sub(r"\n+", "\n", c).strip()


# ------------------------------------------------------------------ page
def page(svg, atlas, site, model):
    chip = site["chip"]
    blocks = model["blocks"]
    area = model["area"]
    info = {}
    for p, b in blocks.items():
        info[p] = {"title": b["title"], "summary": b["summary"], "module": b["module"], "file": f"{b['file']}:{b['line']}",
                   "area": area.get(b["module"]), "ff": b["ff_bits"], "ports": [[q["dir"][0], q["name"], q["width"]] for q in b["ports"]],
                   "tests": b.get("tests", []), "builds": b["builds"], "category": b["category"]}
    for lv in model["views"]:
        b = blocks[lv["parent"]]
        info[lv["self"]] = {"title": f"{b['module']}: own logic", "summary": f"The cells of {short(lv['parent'])} ({b['module']}) outside its submodules: its glue, registers and muxes.",
                            "module": b["module"], "file": f"{b['file']}:{b['line']}", "area": area.get(b["module"]), "ff": None,
                            "ports": [], "tests": b.get("tests", []), "builds": b["builds"], "category": b["category"]}
    data = json.dumps(info, sort_keys=True, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    svg_inner = svg.replace('<svg xmlns="http://www.w3.org/2000/svg"', '<svg xmlns="http://www.w3.org/2000/svg" id="bp"', 1)
    repo = site.get("repo", "")
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="generator" content="docs/tools/blueprint.py; do not edit">
<title>{esc(chip)} blueprint</title>
<meta name="description" content="{esc(chip)}, the whole design as one blueprint sheet drawn from the elaborated RTL.">
<style>
html,body{{margin:0;background:var(--paper);color:var(--ink);font-family:'BP Mono',ui-monospace,Menlo,Consolas,monospace}}
header{{display:flex;flex-wrap:wrap;gap:10px 18px;align-items:center;padding:12px 16px;border-bottom:1px solid var(--ink2)}}
header h1{{font-size:15px;letter-spacing:.14em;margin:0;font-weight:700}}
header a{{color:var(--ink);font-size:13px}}
header .sp{{flex:1}}
button{{font:inherit;font-size:12px;color:var(--ink);background:transparent;border:1px solid var(--ink2);border-radius:4px;padding:5px 9px;cursor:pointer}}
button[aria-pressed=true]{{background:var(--ink);color:var(--paper);border-color:var(--ink)}}
button:focus-visible,a:focus-visible{{outline:2px solid var(--hl);outline-offset:2px}}
main{{display:grid;grid-template-columns:minmax(0,1fr) 320px;gap:0}}
@media (max-width:900px){{main{{grid-template-columns:1fr}}}}
.sheet{{overflow:auto;-webkit-overflow-scrolling:touch;max-height:calc(100vh - 56px)}}
.sheet svg{{display:block;width:100%;height:auto}}
.sheet.full svg{{width:auto;max-width:none}}
aside{{border-left:1px solid var(--ink2);padding:16px;font-size:13px;line-height:1.5;max-height:calc(100vh - 56px);overflow:auto}}
@media (max-width:900px){{aside{{border-left:0;border-top:1px solid var(--ink2);max-height:none}}}}
aside h2{{font-size:14px;letter-spacing:.08em;margin:0 0 4px}}
aside .k{{color:var(--ink2)}}
aside table{{border-collapse:collapse;width:100%;font-size:12px}}
aside td{{padding:2px 4px;border-bottom:1px solid rgba(255,255,255,.12);vertical-align:top}}
aside p{{margin:6px 0}}
.hint{{color:var(--ink2);font-size:12px}}
</style>
</head>
<body>
<header>
<h1>{esc(chip.upper())} · BLUEPRINT</h1>
<a href="index.html">Explorer</a><a href="atlas.html">Chip atlas</a><a href="{esc(repo)}">Repository</a>
<span class="sp"></span>
<button type="button" id="fit" aria-pressed="false">Fit to width</button>
<span role="group" aria-label="Theme"><button type="button" data-t="auto" aria-pressed="true">Auto</button> <button type="button" data-t="light" aria-pressed="false">Light</button> <button type="button" data-t="dark" aria-pressed="false">Dark</button></span>
</header>
<main>
<div class="sheet full" id="sheet">{svg_inner}</div>
<aside id="panel" aria-live="polite">
<h2>How to read it</h2>
<p>Every box is a block from the atlas, which Yosys builds from the submitted RTL. Tab or click a box to see its ports, connections, area and tests; buses to and from it light up. Enter on a block with a balloon jumps to its detail. Escape clears.</p>
<p class="hint">Area numbers are measured cell area per module ({esc(model["area_label"])}). View A is to scale; the schematics are not. Nothing here has run on silicon.</p>
<noscript><p>Without JavaScript the sheet is still complete; hover a box for its summary.</p></noscript>
</aside>
</main>
<script>
(function(){{
"use strict";
var INFO={data};
var root=document.documentElement, svg=document.getElementById("bp"), panel=document.getElementById("panel");
function store(k,v){{try{{if(v===undefined)return localStorage.getItem(k);localStorage.setItem(k,v);}}catch(e){{return null;}}}}
function theme(t){{if(t==="auto")root.removeAttribute("data-theme");else root.setAttribute("data-theme",t);
  document.querySelectorAll("[data-t]").forEach(function(b){{b.setAttribute("aria-pressed",String(b.dataset.t===t));}});store("bp-theme",t);}}
theme(store("bp-theme")||"auto");
document.querySelectorAll("[data-t]").forEach(function(b){{b.addEventListener("click",function(){{theme(b.dataset.t);}});}});
var fit=document.getElementById("fit"), sheet=document.getElementById("sheet");
fit.addEventListener("click",function(){{var on=fit.getAttribute("aria-pressed")!=="true";fit.setAttribute("aria-pressed",String(on));sheet.classList.toggle("full",!on);}});
// path lengths for the ink-in animation
svg.querySelectorAll(".draw .w,.draw .bx,.draw .frame").forEach(function(p){{var L=0;try{{L=Math.ceil(p.getTotalLength?p.getTotalLength():0);}}catch(e){{}}if(L)p.style.setProperty("--len",L);}});
function esc(s){{return String(s).replace(/[&<>"]/g,function(c){{return {{"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}}[c];}});}}
function name(k){{return k.indexOf("#own")>0?"own logic":k.split("/").pop();}}
function clear(){{svg.querySelectorAll(".on").forEach(function(e){{e.classList.remove("on");}});svg.classList.remove("dimmed");}}
function show(g){{
  clear();var k=g.dataset.key, I=INFO[k];if(!I)return;
  svg.querySelectorAll('.blk[data-key="'+CSS.escape(k)+'"],.cell[data-key="'+CSS.escape(k.replace("#own",""))+'"]').forEach(function(e){{e.classList.add("on");}});
  var conn=[];
  var view=svg.querySelector('.view .blk.vf[data-key="'+CSS.escape(k)+'"]');
  if(view)view.closest(".view").querySelectorAll(".bus.port").forEach(function(b){{b.classList.add("on");}});
  svg.querySelectorAll(".bus").forEach(function(b){{if(b.dataset.a===k||b.dataset.b===k){{b.classList.add("on");
    var o=b.dataset.a===k?b.dataset.b:b.dataset.a;conn.push([o==="FRAME"?"ports of the view":name(o),b.dataset.bits,b.dataset.nets]);}}}});
  svg.classList.add("dimmed");
  var h="<h2>"+esc(name(k))+"</h2><p class=k>"+esc(I.module)+" · "+esc(I.file)+"</p><p><b>"+esc(I.title)+".</b> "+esc(I.summary)+"</p>";
  h+="<table><tr><td class=k>area</td><td>"+(I.area==null?"not in the tile build":I.area.toLocaleString("en-US",{{minimumFractionDigits:1,maximumFractionDigits:1}})+" µm² (own cells, measured)")+"</td></tr>";
  if(I.ff!=null)h+="<tr><td class=k>flip-flops</td><td>"+I.ff+"</td></tr>";
  h+="<tr><td class=k>category</td><td>"+esc(I.category)+"</td></tr><tr><td class=k>builds</td><td>"+esc(I.builds.join(", "))+"</td></tr>";
  if(I.tests.length)h+="<tr><td class=k>tests</td><td>make "+esc(I.tests.join(", "))+"</td></tr>";
  h+="</table>";
  if(conn.length){{h+="<h2 style='margin-top:12px'>Connections</h2><table>";conn.forEach(function(c){{h+="<tr><td>"+esc(c[0])+"</td><td>"+esc(c[1])+" b</td><td class=k>"+esc(c[2])+"</td></tr>";}});h+="</table>";}}
  if(I.ports.length){{h+="<h2 style='margin-top:12px'>Ports</h2><table>";I.ports.forEach(function(p){{h+="<tr><td class=k>"+(p[0]==="i"?"in":p[0]==="o"?"out":"inout")+"</td><td>"+esc(p[1])+"</td><td>"+p[2]+"</td></tr>";}});h+="</table>";}}
  panel.innerHTML=h;
}}
svg.querySelectorAll(".blk[data-key]").forEach(function(g){{
  g.addEventListener("focus",function(){{show(g);}});
  g.addEventListener("mouseenter",function(){{show(g);}});
  g.addEventListener("click",function(){{g.focus();show(g);}});
  g.addEventListener("keydown",function(e){{
    if((e.key==="Enter"||e.key===" ")&&g.dataset.jump){{e.preventDefault();var v=document.getElementById(g.dataset.jump);
      if(v){{var t=v.querySelector(".blk");v.scrollIntoView({{block:"center",inline:"center",behavior:matchMedia("(prefers-reduced-motion: reduce)").matches?"auto":"smooth"}});if(t)t.focus({{preventScroll:true}});}}}}
  }});
}});
document.addEventListener("keydown",function(e){{if(e.key==="Escape"){{clear();if(document.activeElement&&document.activeElement.blur)document.activeElement.blur();}}}});
}})();
</script>
</body>
</html>
"""


# ------------------------------------------------------------------ checks
def verify(svg, model, atlas, site):
    """The drawing agrees with the atlas. Returns a list of problems."""
    errs = []
    blocks = model["blocks"]
    area = model["area"]
    drawn = re.findall(r'<g class="blk[^"]*" data-key="([^"]+)"', svg)
    keys = [k for k in drawn if "#own" not in k]
    top = atlas["top"]
    want = sorted(p for p in blocks if p != top)
    if sorted(keys) != want:
        missing = sorted(set(want) - set(keys))
        extra = sorted(set(keys) - set(want))
        dup = sorted({k for k in keys if keys.count(k) > 1})
        errs.append(f"blocks drawn {len(keys)}, atlas has {len(want)}; missing {missing}, extra {extra}, twice {dup}")
    if top not in re.findall(r'<g class="wrap" data-key="([^"]+)"', svg):
        errs.append("the pin wrapper is not drawn")
    # every printed area and flip-flop count equals the atlas (read back from the sheet)
    for key, a_s, ff_s, inner in re.findall(r'<g class="blk[^"]*" data-key="([^"]+)" data-area="([^"]+)" data-ff="([^"]+)"[^>]*>(.*?)</g>', svg):
        own = key.endswith("#own")
        b = blocks.get(key[:-4] if own else key)
        if b is None:
            errs.append(f"sheet draws {key}, which the atlas does not have")
            continue
        a = area.get(b["module"])
        want_a = fnum(a) if a is not None else "-"
        if a_s != want_a:
            errs.append(f"{key}: sheet says {a_s} µm², atlas {want_a}")
        if not own and ff_s != str(b["ff_bits"]):
            errs.append(f"{key}: sheet says {ff_s} flip-flops, atlas {b['ff_bits']}")
    for lv in model["views"]:
        # every net accounted for once
        if sorted(lv["account"]) != list(range(len(lv["nets"]))):
            errs.append(f"{lv['parent']}: nets not all accounted for")
        # every bus width = sum over receiving ports of the bits the atlas lists
        for (a_, b_), bus in lv["buses"].items():
            tot = 0
            for (dst, dp), bits in bus["bits"].items():
                m = 0
                for n in lv["nets"]:
                    for l in n["loads"]:
                        if l["block"] == dst and l["port"] == dp and n["net"] in bus["nets"]:
                            m = max(m, l["bits"])
                if dst.endswith("#own"):
                    m = bits
                tot += m
            if tot != sum(bus["bits"].values()):
                errs.append(f"{a_}|{b_}: bus width {sum(bus['bits'].values())}, atlas {tot}")
            drawn_bits = re.findall(r'<g class="bus" data-a="%s" data-b="%s" data-bits="(\d+)"' % (re.escape(esc(a_)), re.escape(esc(b_))), svg)
            if drawn_bits != [str(tot)]:
                errs.append(f"{a_}|{b_}: drawn {drawn_bits}, atlas {tot}")
        # each atlas net with two blocks of this view on it appears in some bus, flag or frame wire
        for i, n in enumerate(lv["nets"]):
            if lv["account"].get(i) == "wire":
                ends = {e["block"] for e in n["drivers"] + n["loads"]}
                if len(ends) > 1:
                    found = any(n["net"] in b["nets"] for b in lv["buses"].values()) or any(n["net"] in f["nets"] for f in lv["frame"].values())
                    if not found:
                        errs.append(f"{lv['parent']}: net {n['net']} is not drawn")
        # no wire segment crosses a box it does not end on
        for r, pts in zip(lv["routes"], lv["paths"]):
            ends = {r["a"], r.get("b")}
            for (x1, y1), (x2, y2) in zip(pts, pts[1:]):
                for node, (bx, by, bw, bh) in lv["boxes"].items():
                    if node in ends:
                        continue
                    if seg_hits(x1, y1, x2, y2, bx, by, bw, bh):
                        errs.append(f"{lv['parent']}: a wire of {short(r['a'])} crosses {short(node)}")
        # boxes do not overlap
        bl = list(lv["boxes"].items())
        for (n1, b1), (n2, b2) in itertools.combinations(bl, 2):
            if b1[0] < b2[0] + b2[2] and b2[0] < b1[0] + b1[2] and b1[1] < b2[1] + b2[3] and b2[1] < b1[1] + b1[3]:
                errs.append(f"{lv['parent']}: {short(n1)} overlaps {short(n2)}")
    # the totals in the title block
    total = sum(area.get(b["module"], 0) for b in blocks.values() if "tile" in b["builds"])
    if f"{fnum(total)} µm²" not in svg:
        errs.append(f"total cell area {fnum(total)} µm² not printed")
    if abs(total - atlas["area"]["total_hierarchical_um2"]) > 1.0:
        errs.append(f"tile modules sum to {total}, atlas total {atlas['area']['total_hierarchical_um2']}")
    die = site["die_um"]
    if f"{die[0]:g} µm" not in svg or f"{die[1]:g} µm" not in svg:
        errs.append("die dimensions not printed")
    return errs


def seg_hits(x1, y1, x2, y2, bx, by, bw, bh):
    e = 0.5
    if y1 == y2:
        return by + e < y1 < by + bh - e and min(x1, x2) < bx + bw - e and max(x1, x2) > bx + e
    if x1 == x2:
        return bx + e < x1 < bx + bw - e and min(y1, y2) < by + bh - e and max(y1, y2) > by + e
    return True


def build(atlas, site, font_b64):
    svg, model, size = sheet(atlas, site, font_b64)
    psvg, _, _ = sheet(atlas, site, None, for_page=True)
    psvg = psvg.replace("<style>", "<style>" + (f"@font-face{{font-family:'BP Mono';src:url(data:font/woff2;base64,{font_b64}) format('woff2');font-weight:300 800}}" if font_b64 else ""), 1)
    html = page(psvg, atlas, site, model)
    return svg, html, model


def load_inputs():
    atlas = json.load(open(ATLAS))
    site = json.load(open(SITE))
    font = base64.b64encode(open(FONT, "rb").read()).decode() if os.path.exists(FONT) else None
    return atlas, site, font


def mutants(atlas, site, font):
    """Each mutant breaks the drawing (or its source) one way; --check must notice."""
    good_svg, good_html, model = build(atlas, site, font)

    def drawn_from(mut_atlas):
        """Draw from the real atlas but verify against a changed one (a stale drawing)."""
        m = build_model(mut_atlas)
        for lv in m["views"]:
            layout_view(lv, m["blocks"], m["area"], m["kids"])
        return verify(good_svg, m, mut_atlas, site)

    cases = []

    def case(name, fn):
        cases.append((name, fn))

    def m_area(a):
        a["area"]["modules_um2"][sorted(a["area"]["modules_um2"])[3]] += 1.0
    def m_ff(a):
        a["blocks"][2]["ff_bits"] += 1
    def m_width(a):
        for n in a["nets"]:
            if n["width"] > 1 and len(n["drivers"]) == 1 and n["drivers"][0]["block"] != n["in"]:
                for l in n["loads"]:
                    if l["block"] != n["in"]:
                        l["bits"] += 1
                        return
    def m_newnet(a):
        paths = [b["path"] for b in a["blocks"]]
        par = max({p.rsplit("/", 1)[0] for p in paths if "/" in p}, key=lambda q: (sum(1 for p in paths if p.rsplit("/", 1)[0] == q), q))
        sib = sorted(p for p in paths if p.rsplit("/", 1)[0] == par)
        pairs = {tuple(sorted((d["block"], l["block"]))) for n in a["nets"] if n["in"] == par for d in n["drivers"] for l in n["loads"]}
        for x, y in itertools.combinations(sib, 2):
            if (x, y) not in pairs:
                bx = next(b for b in a["blocks"] if b["path"] == x)
                by_ = next(b for b in a["blocks"] if b["path"] == y)
                po = next(q for q in bx["ports"] if q["dir"] == "output")
                pi = next(q for q in by_["ports"] if q["dir"] == "input")
                a["nets"].append({"net": "mutant_net", "in": par, "width": 3, "const_bits": 0,
                                  "drivers": [{"block": x, "port": po["name"], "bits": 3}],
                                  "loads": [{"block": y, "port": pi["name"], "bits": 3}]})
                return
        raise SystemExit("no unconnected sibling pair for the mutant")

    def m_block(a):
        b = copy.deepcopy([x for x in a["blocks"] if x["path"].count("/") >= 2][0])
        b["path"] = b["path"] + "_mutant"
        a["blocks"].append(b)

    case("area of one module +1 µm²", m_area)
    case("flip-flop count +1", m_ff)
    case("a bus one bit wider", m_width)
    case("a new net between two blocks", m_newnet)
    case("a new block", m_block)
    ok = 0
    for name, fn in cases:
        a = copy.deepcopy(atlas)
        fn(a)
        errs = drawn_from(a)
        caught = bool(errs)
        ok += caught
        print(f"  mutant {name}: {'caught: ' + errs[0] if caught else 'NOT CAUGHT'}")
    # drawing-side mutants: break the output, verify against the real atlas
    def svg_mut(name, f):
        nonlocal ok
        s = f(good_svg)
        errs = verify(s, model, atlas, site)
        caught = bool(errs) and s != good_svg
        ok += caught
        print(f"  mutant {name}: {'caught: ' + errs[0] if caught else 'NOT CAUGHT'}")
    first_blk = re.search(r'<g class="blk[^"]*" data-key="([^"]+)"', good_svg).group(1)
    svg_mut("a block left out of the sheet", lambda s: s.replace(f'data-key="{first_blk}"', 'data-key="gone"', 1))
    svg_mut("a bus drawn with the wrong width", lambda s: re.sub(r'(<g class="bus" data-a="[^"]+" data-b="[^"]+" data-bits=")(\d+)', lambda m: m.group(1) + str(int(m.group(2)) + 1), s, count=1))
    # geometry mutant: move a box onto its neighbour
    m2 = build_model(atlas)
    for lv in m2["views"]:
        layout_view(lv, m2["blocks"], m2["area"], m2["kids"])
    lv = max(m2["views"], key=lambda v: len(v["nodes"]))
    n1, n2 = lv["nodes"][0], lv["nodes"][1]
    lv["boxes"][n1] = lv["boxes"][n2]
    errs = verify(good_svg, m2, atlas, site)
    caught = any("overlaps" in e or "crosses" in e for e in errs)
    ok += caught
    print(f"  mutant a box moved onto another: {'caught: ' + [e for e in errs if 'overlaps' in e or 'crosses' in e][0] if caught else 'NOT CAUGHT'}")
    total = len(cases) + 3
    print(f"blueprint.py --mutants: {ok}/{total} caught")
    return ok == total


def main():
    atlas, site, font = load_inputs()
    if "--mutants" in sys.argv:
        sys.exit(0 if mutants(atlas, site, font) else 1)
    svg, html, model = build(atlas, site, font)
    again, html2, _ = build(atlas, site, font)
    if svg != again or html != html2:
        sys.exit("blueprint.py: two builds differ (not deterministic)")
    errs = verify(svg, model, atlas, site)
    nb = sum(len(lv["buses"]) for lv in model["views"])
    nviews = len(model["views"])
    if "--check" in sys.argv:
        bad = list(errs)
        for path, want in ((SVG_OUT, svg), (HTML_OUT, html)):
            if not os.path.exists(path):
                bad.append(f"{path} is missing (run python3 docs/tools/blueprint.py)")
            elif open(path, encoding="utf-8").read() != want:
                bad.append(f"{path} is out of date (run python3 docs/tools/blueprint.py)")
        if bad:
            for e in bad:
                print("blueprint.py: " + e)
            sys.exit(1)
        print(f"blueprint.py --check: {len(model['blocks'])} blocks, {nviews} views, {nb} buses, {len(atlas['nets'])} nets accounted for; outputs up to date")
        return
    if errs:
        for e in errs:
            print("blueprint.py: " + e)
        sys.exit(1)
    os.makedirs(os.path.dirname(SVG_OUT), exist_ok=True)
    with open(SVG_OUT, "w", encoding="utf-8") as f:
        f.write(svg)
    with open(HTML_OUT, "w", encoding="utf-8") as f:
        f.write(html)
    print(f"wrote {SVG_OUT} ({len(svg) // 1024} KB) and {HTML_OUT} ({len(html) // 1024} KB): {nviews} views, {nb} buses")


if __name__ == "__main__":
    main()
