#!/usr/bin/env python3
"""datasheet.py — the preliminary datasheet, generated from the repo's own sources.

    python3 docs/tools/datasheet.py            write docs/DATASHEET.md
    python3 docs/tools/datasheet.py --check    fail if DATASHEET.md is stale or a
                                               claim breaks a rule (make docs)
    python3 docs/tools/datasheet.py --mutants  break a source or a claim in a
                                               scratch copy; --check must fail

Nothing in the datasheet is typed by hand twice. Each section comes from the
file that defines it, so the datasheet cannot drift from the chip:

    info.yaml              title, description, clock, tiles, top, every pin
    src/... tp_pkg.sv      register offsets and Xpulse encodings (SR_*, TF3_*, TCTL_*)
    src/... sync_unit.sv   the status word, bit by bit
    the SoC top            timing-unit parameters (channels, queue depth, LATE)
    periph / host header   the GPIO-UART register table or the serial protocol
    docs/progress.json     the status table, verbatim with its evidence
    README.md              the manufacturing-facts table, verbatim
    docs/datasheet.json    the per-chip prose: features, timing, limitations

Every claim in docs/datasheet.json carries a label, and the label decides
what else it needs:

    measured   version + command, and a "verify" pattern found in the test or
               Makefile that enforces the number (so a weakened test fails here)
    design     a "verify" pattern found in the RTL that makes it true
    estimate   a "basis" saying what it is estimated from

A verify pattern is a regular expression that must match in its file. If the
RTL or the test changes, the pattern stops matching and --check fails until
the claim is re-measured. Electrical characteristics are never invented: no
silicon exists, and the datasheet says so.
"""
import json, os, re, shutil, sys, tempfile

OUT = "docs/DATASHEET.md"
CFG = "docs/datasheet.json"
LABELS = ("measured", "design", "estimate")
STATE = {"done": "done", "doing": "in progress", "todo": "not started", "blocked": "blocked"}


def read(root, path):
    with open(os.path.join(root, path), encoding="utf-8") as f:
        return f.read()


# ---------------------------------------------------------------- sources

def info_yaml(root):
    """The few keys of info.yaml the datasheet uses; a tiny parser keeps it
    dependency-free (the file is flat 'key: "value"' lines)."""
    proj, pins, sect = {}, {}, None
    for raw in read(root, "info.yaml").splitlines():
        line = raw.split("#", 1)[0].rstrip() if not raw.lstrip().startswith(("ui", "uo", "uio")) else raw.rstrip()
        if not line.strip():
            continue
        if not line.startswith(" "):
            sect = line.rstrip(":").strip()
            continue
        m = re.match(r'\s+([\w\[\]]+):\s*"(.*)"\s*$', line) or re.match(r"\s+([\w\[\]]+):\s*([^\s#]+)", line)
        if not m:
            continue
        k, v = m.group(1), m.group(2)
        if sect == "project":
            proj[k] = v
        elif sect == "pinout":
            pins[k] = v
    return proj, pins


def soc_params(root, path):
    txt = read(root, path)
    out = {}
    for m in re.finditer(r"parameter\s+(?:int|bit|logic\s*\[[^\]]*\])?\s*(\w+)\s*=\s*([^,\n)]+)", txt):
        out.setdefault(m.group(1), m.group(2).split("//")[0].strip().rstrip(","))
    return out


def sv_value(s):
    s = s.strip()
    m = re.fullmatch(r"(\d+)?'([bdh])([0-9a-fA-F_]+)", s)
    if m:
        return int(m.group(3).replace("_", ""), {"b": 2, "d": 10, "h": 16}[m.group(2)])
    return int(s)


def tile_text(text):
    """The source as the Tiny Tapeout tile compiles it: no feature define is
    set, so `ifdef blocks drop out and `ifndef / `else blocks stay. The
    datasheet describes the tile; general-build-only constants (such as
    TCTL_PER) are not part of it."""
    out, stack = [], []          # stack of (taking, any_taken)
    for line in text.splitlines(True):
        t = line.strip()
        m = re.match(r"`(ifdef|ifndef|elsif|else|endif)\b\s*(\w*)", t)
        if m:
            kw = m.group(1)
            if kw in ("ifdef", "ifndef"):
                take = (kw == "ifndef")
                stack.append((take, take))
            elif kw == "elsif":
                stack[-1] = (False, stack[-1][1])     # no define is ever set
            elif kw == "else":
                stack[-1] = (not stack[-1][1], True)
            else:
                stack.pop()
            continue
        if all(tk for tk, _ in stack):
            out.append(line)
    return "".join(out)


def pkg_consts(root, path, prefix):
    rows = []
    for m in re.finditer(r"localparam\s+logic\s*\[[^\]]*\]\s*(" + prefix + r"\w*)\s*=\s*([^;]+);(?:[ \t]*//[ \t]*(.*))?", tile_text(read(root, path))):
        rows.append((m.group(1), sv_value(m.group(2)), (m.group(3) or "").strip()))
    return rows


def status_bits(root, path):
    rows = []
    for m in re.finditer(r"status\[([^\]]+)\]\s*=\s*(\w+);(?:\s*//\s*(.*))?", read(root, path)):
        rows.append((m.group(1).replace(" ", ""), m.group(2), (m.group(3) or "").strip()))
    return rows


def bit_range(expr, params):
    """'8+:NCMP' or 'PTRW:0' or '6' -> '9:8', '1:0', '6', using integer parameters."""
    env = {k: sv_value(v) for k, v in params.items() if re.fullmatch(r"(\d+)?'?[bdh]?[0-9a-fA-F_]+", v.strip())}
    val = lambda s: eval(s, {"__builtins__": {}}, env)
    if "+:" in expr:
        lo, w = expr.split("+:")
        lo = val(lo)
        hi = lo + val(w) - 1
    elif ":" in expr:
        hi, lo = (val(x) for x in expr.split(":"))
    else:
        return str(val(expr))
    return str(lo) if hi == lo else f"{hi}:{lo}"


def header_table(root, path, start, stop):
    """Lines of a module's header comment between two marker regexes."""
    lines, on = [], False
    for raw in read(root, path).splitlines():
        if not raw.startswith("//"):
            if on:
                break
            continue
        body = raw[2:]
        if re.search(start, body):
            on = True
        if on:
            if stop and re.search(stop, body) and lines:
                break
            lines.append(body.rstrip())
    while lines and not lines[-1].strip():
        lines.pop()
    if not lines:
        raise ValueError(f"{path}: header table /{start}/ not found")
    return lines


def readme_table(root, heading):
    lines = read(root, "README.md").splitlines()
    for i, l in enumerate(lines):
        if re.fullmatch(r"#+\s+" + re.escape(heading), l.strip()):
            rows = []
            for l2 in lines[i + 1:]:
                if l2.startswith("|"):
                    rows.append(l2)
                elif rows:
                    break
            return rows
    raise ValueError(f"README.md: no '{heading}' table")


# ---------------------------------------------------------------- claims

def claim_problems(root, cfg):
    bad = []
    for sect in cfg["sections"]:
        for c in sect["claims"]:
            where = f"{sect['title']} / {c.get('text', '?')[:50]}"
            lab = c.get("label")
            if lab not in LABELS:
                bad.append(f"{where}: label must be one of {', '.join(LABELS)}")
                continue
            if lab == "measured":
                for k in ("version", "command"):
                    if not c.get(k):
                        bad.append(f"{where}: measured needs {k}")
            m = re.fullmatch(r"make -C (\S+) ([\w-]+(?: [\w-]+)*)(?: \S+=\S+)*", c.get("command", ""))
            if lab == "measured" and c.get("command", "").startswith("make") and not m:
                bad.append(f"{where}: command must be 'make -C <dir> <target>'")
            if m:
                try:
                    mk = read(root, f"{m.group(1)}/Makefile")
                except OSError:
                    mk = ""
                for tgt in m.group(2).split():
                    if not re.search(r"^" + re.escape(tgt) + r":", mk, re.M):
                        bad.append(f"{where}: no target '{tgt}' in {m.group(1)}/Makefile")
            if lab == "estimate" and not c.get("basis"):
                bad.append(f"{where}: estimate needs a basis")
            if lab in ("measured", "design") and not c.get("verify"):
                bad.append(f"{where}: {lab} needs a verify pattern in the file that enforces it")
            for v in c.get("verify", []):
                try:
                    txt = read(root, v["file"])
                except OSError:
                    bad.append(f"{where}: verify file {v['file']} missing")
                    continue
                if not re.search(v["pattern"], txt, re.M):
                    bad.append(f"{where}: /{v['pattern']}/ no longer matches {v['file']}")
    return bad


def badge(name, words):
    """A coloured label drawn by docs/tools/spectrum.py; its alt text is the label's words."""
    return f"![{words}](images/badges/{name}.svg)"


def evidence(c):
    if c["label"] == "measured":
        return f"{badge('measured', 'measured')} ({c['version']}, `{c['command']}`)"
    if c["label"] == "design":
        files = ", ".join(sorted({f"`{v['file']}`" for v in c["verify"]}))
        return f"{badge('design', 'by design')} ({files})"
    return f"{badge('estimate', 'estimate')} ({c['basis']})"


# ---------------------------------------------------------------- render

def md_escape(s):
    return s.replace("|", "\\|")


def render(root):
    cfg = json.loads(read(root, CFG))
    proj, pins = info_yaml(root)
    prog = json.loads(read(root, "docs/progress.json"))
    params = dict(soc_params(root, cfg["unit"]))
    soc = soc_params(root, cfg["soc"])
    params.update(soc)
    where = {k: (f"set in `{cfg['soc']}`" if k in soc else f"the default in `{cfg['unit']}`") for k in params}
    clock = int(proj["clock_hz"])
    o = []
    o.append(f"# {cfg['product']} — preliminary datasheet")
    o.append("")
    o.append(f"![{cfg['product']}: the README banner, drawn by docs/tools/hero.py from the measured cell area and the recorded deadline](images/hero.svg)")
    o.append("")
    o.append("<!-- generated by docs/tools/datasheet.py from the files listed under Sources; do not edit -->")
    o.append("")
    o.append(f"**{proj['title']}**")
    o.append("")
    o.append(f"> **Preliminary.** No {cfg['product']} chip has been fabricated, so nothing here is a silicon "
             "measurement. Every number is labelled: *measured* (with the version and the command that "
             "produced it, in simulation or in the open-source flow), *by design* (with the RTL file that makes "
             "it true) or *estimate* (with what it is estimated from). Regenerate with "
             "`python3 docs/tools/datasheet.py`; `make -C test docs` fails if this file is stale.")
    o.append("")
    o.append(proj["description"] + ".")
    o.append("")

    o.append("## Summary")
    o.append("")
    o.append("| | |")
    o.append("|---|---|")
    o.append(f"| Top module | `{proj['top_module']}` (`info.yaml`) |")
    o.append(f"| Tiny Tapeout tiles | {proj['tiles']} (`info.yaml`) |")
    o.append(f"| Design clock | {clock / 1e6:g} MHz (`info.yaml` clock_hz) |")
    o.append(f"| Timebase tick | {1e9 / clock:g} ns, one tick per clock (`info.yaml` clock_hz) |")
    tu = cfg["timing_params"]
    o.append("| Timing unit | " + ", ".join(v.format(params[k]) for k, v in tu.items()) + f" (`{cfg['soc']}` parameters) |")
    for k, label in cfg.get("flag_params", {}).items():
        on = sv_value(params[k]) != 0
        o.append(f"| {label} | {'built' if on else 'not built in this tile'} ({k} = {params[k]}, {where[k]}) |")
    o.append("")

    for sect in cfg["sections"]:
        if sect.get("after") == "summary":
            o += render_section(sect)

    o.append("## Status")
    o.append("")
    o.append("From `docs/progress.json` (the same source as the README's progress table). Only measured steps count as done.")
    o.append("")
    o.append("| Milestone | Step | State | Evidence or next step |")
    o.append("|---|---|---|---|")
    for ms in prog["milestones"]:
        for st in ms["steps"]:
            if st["state"] in ("done", "doing"):
                ev = st["evidence"]
                det = f"{ev['result']}; {badge('measured', 'measured')} ({ev['version']}, `{ev['command']}`)"
            else:
                det = "next: " + st.get("next", "")
            o.append(f"| {ms['name']} | {md_escape(st['step'])} | {badge(st['state'], STATE[st['state']])} | {md_escape(det)} |")
    o.append("")

    o.append("## Pin description")
    o.append("")
    o.append("From `info.yaml`. `ui` pins are inputs, `uo` pins outputs; `uio` pins are bidirectional pads "
             "whose direction the design sets with `uio_oe`. All 24 IOs plus `clk` and `rst_n` (active low) "
             "come from the Tiny Tapeout multiplexer.")
    o.append("")
    o.append("| Pin | Pad | Function |")
    o.append("|---|---|---|")
    kind = {"ui": "input", "uo": "output", "uio": "bidirectional"}
    for p, fn in pins.items():
        o.append(f"| `{p}` | {kind[p.split('[')[0]]} | {md_escape(fn)} |")
    o.append("| `clk` | input | design clock |")
    o.append("| `rst_n` | input | reset, active low |")
    o.append("")

    o.append("## Timing-unit registers")
    o.append("")
    o.append(cfg["registers_intro"])
    o.append("")
    o.append("| Offset | Byte address | Name | Access | Meaning |")
    o.append("|---|---|---|---|---|")
    for name, val, com in pkg_consts(root, cfg["pkg"], "SR_"):
        acc, _, meaning = com.partition(" ")
        o.append(f"| {val} | `0x{val * 4:02X}` | `{name[3:]}` | {acc} | {md_escape(meaning.strip())} |")
    o.append("")
    o.append(f"**Status word** (`STAT`), from `{cfg['unit']}`:")
    o.append("")
    o.append("| Bits | Field | Note |")
    o.append("|---|---|---|")
    for bits, field, com in status_bits(root, cfg["unit"]):
        o.append(f"| {bit_range(bits, params)} | `{field}` | {md_escape(cfg['status_fields'][field])} |")
    o.append("")

    if cfg.get("periph"):
        o.append("## GPIO and UART registers")
        o.append("")
        o.append(f"Offsets from `0x3000_0000`, from the header of `{cfg['periph']}`:")
        o.append("")
        o.append("```")
        o += header_table(root, cfg["periph"], r"offset\s+name", r"^\s*$")
        o.append("```")
        o.append("")

    if cfg.get("host"):
        o.append("## Serial protocol")
        o.append("")
        o.append(f"From the header of `{cfg['host']}`; the byte values below are its `CMD_*`/`RSP_*` constants.")
        o.append("")
        o.append("```")
        o += header_table(root, cfg["host"], r"host -> chip", r"^\s*$")
        o.append("```")
        o.append("")
        o.append("| Constant | Byte |")
        o.append("|---|---|")
        txt = read(root, cfg["host"])
        for m in re.finditer(r"localparam\s+logic\s*\[7:0\]\s*((?:CMD|RSP)_\w+)\s*=\s*([^;]+);", txt):
            o.append(f"| `{m.group(1)}` | `0x{sv_value(m.group(2)):02X}` |")
        ver = re.search(r"VERSION\s*=\s*([^\s,)]+)", txt)
        o.append(f"| `VERSION` (ping reply) | `0x{sv_value(ver.group(1)):02X}` |")
        o.append("")

    if cfg.get("isa"):
        o.append("## Xpulse instructions")
        o.append("")
        opc = [c for c in pkg_consts(root, cfg["pkg"], "OPC_CUSTOM0")][0]
        o.append(f"Opcode custom-0 (`{opc[1]:07b}`), R-type; funct3 picks the operation and, for funct3 "
                 f"`111`, funct7 picks the control sub-operation. From `{cfg['pkg']}`:")
        o.append("")
        o.append("| funct3 | funct7 | Operation |")
        o.append("|---|---|---|")
        ctl = None
        for name, val, com in pkg_consts(root, cfg["pkg"], "TF3_"):
            if name == "TF3_CTL":
                ctl = val
                continue
            o.append(f"| `{val:03b}` | — | {md_escape(com)} |")
        for name, val, com in pkg_consts(root, cfg["pkg"], "TCTL_"):
            o.append(f"| `{ctl:03b}` | {val} | {md_escape(com)} |")
        o.append("")

    for sect in cfg["sections"]:
        if sect.get("after") != "summary":
            o += render_section(sect)

    o.append("## Physical")
    o.append("")
    o.append("The README's manufacturing-facts table, verbatim (each row's source is in `docs/MANUFACTURING.md`):")
    o.append("")
    o += readme_table(root, "Manufacturing facts")
    o.append("")

    o.append("## Electrical characteristics")
    o.append("")
    o.append("**Not characterized.** No chip exists, so there are no measured supply currents, IO levels, "
             "rise times or temperature limits for this design. Supply and IO voltages are set by the Tiny "
             "Tapeout platform (see Physical). Timing margins above come from static timing analysis of the "
             "routed layout, not from a part on a bench.")
    o.append("")

    o.append("## Sources")
    o.append("")
    src = ["info.yaml", "docs/progress.json", "README.md", CFG, cfg["pkg"], cfg["unit"], cfg["soc"]]
    src += [cfg[k] for k in ("periph", "host") if cfg.get(k)]
    for sect in cfg["sections"]:
        for c in sect["claims"]:
            src += [v["file"] for v in c.get("verify", [])]
    for s in sorted(set(src)):
        o.append(f"- `{s}`")
    o.append("")
    return "\n".join(o)


def render_section(sect):
    o = [f"## {sect['title']}", ""]
    if sect.get("intro"):
        o += [sect["intro"], ""]
    o.append("| | Evidence |")
    o.append("|---|---|")
    for c in sect["claims"]:
        o.append(f"| {md_escape(c['text'])} | {md_escape(evidence(c))} |")
    o.append("")
    return o


# ---------------------------------------------------------------- modes

def check(root):
    cfg = json.loads(read(root, CFG))
    bad = claim_problems(root, cfg)
    proj, pins = info_yaml(root)
    if len(pins) != 24:
        bad.append(f"info.yaml: {len(pins)} pins, expected 24")
    if not pkg_consts(root, cfg["pkg"], "SR_"):
        bad.append(f"{cfg['pkg']}: no SR_* register offsets found")
    for name, _, com in pkg_consts(root, cfg["pkg"], "SR_"):
        if com.partition(" ")[0] not in ("R", "W", "RW"):
            bad.append(f"{cfg['pkg']}: {name} comment must start with R, W or RW")
    fields = [f for _, f, _ in status_bits(root, cfg["unit"])]
    if not fields:
        bad.append(f"{cfg['unit']}: no status bits found")
    for f in fields:
        if f not in cfg.get("status_fields", {}):
            bad.append(f"{cfg['unit']}: status field {f} has no description in {CFG}")
    for f in cfg.get("status_fields", {}):
        if f not in fields:
            bad.append(f"{CFG}: status field {f} is not in {cfg['unit']}")
    if cfg.get("isa") and len(pkg_consts(root, cfg["pkg"], "TF3_")) + len(pkg_consts(root, cfg["pkg"], "TCTL_")) - 1 != cfg["isa"]:
        bad.append(f"{cfg['pkg']}: Xpulse instruction count is not {cfg['isa']}")
    try:
        want = render(root)
    except (KeyError, ValueError, IndexError) as e:
        bad.append(f"render failed: {e!r}")
        want = None
    if want is not None:
        try:
            have = read(root, OUT)
        except OSError:
            have = None
        if have != want:
            bad.append(f"{OUT} is stale or hand-edited: run python3 docs/tools/datasheet.py")
    return bad


def mutate(path, old, new, count=1):
    txt = open(path, encoding="utf-8").read()
    if old not in txt:
        raise SystemExit(f"mutant setup: '{old}' not in {path}")
    open(path, "w", encoding="utf-8").write(txt.replace(old, new, count))


def edit_cfg(path, fn):
    cfg = json.load(open(path, encoding="utf-8"))
    fn(cfg)
    open(path, "w", encoding="utf-8").write(json.dumps(cfg, indent=2, ensure_ascii=False) + "\n")


def first_claim(cfg, label):
    for s in cfg["sections"]:
        for c in s["claims"]:
            if c["label"] == label:
                return c
    raise SystemExit(f"mutant setup: no {label} claim")


def mutants(root):
    cfg = json.loads(read(root, CFG))
    unit, pkg = cfg["unit"], cfg["pkg"]
    meas = first_claim(cfg, "measured")["verify"][0]
    des = first_claim(cfg, "design")["verify"][0]
    cases = [
        ("pin function changed in info.yaml", lambda d: mutate(f"{d}/info.yaml", "TRIG0", "TRIGX")),
        ("register offset moved in the package", lambda d: mutate(f"{d}/{pkg}", "SR_PULSE = 4'hA", "SR_PULSE = 4'hB")),
        ("status bit moved in the RTL", lambda d: mutate(f"{d}/{unit}", "status[6]", "status[3]")),
        ("progress.json result edited", lambda d: mutate(f"{d}/docs/progress.json", '"result": "', '"result": "X', 1)),
        ("datasheet hand-edited", lambda d: mutate(f"{d}/{OUT}", "## Pin description", "## Pins")),
        ("measured claim loses its command", lambda d: edit_cfg(f"{d}/{CFG}", lambda c: first_claim(c, "measured").pop("command"))),
        ("estimate claim loses its basis", lambda d: edit_cfg(f"{d}/{CFG}", lambda c: first_claim(c, "estimate").pop("basis"))),
        ("claim relabelled to an unknown label", lambda d: edit_cfg(f"{d}/{CFG}", lambda c: first_claim(c, "design").update(label="typical"))),
        ("measured claim names a make target that does not exist", lambda d: edit_cfg(f"{d}/{CFG}", lambda c: first_claim(c, "measured").update(command="make -C test nosuchtarget"))),
        ("test weakened under a measured claim", lambda d: mutate(f"{d}/{meas['file']}", re.search(meas["pattern"], read(root, meas["file"]), re.M).group(0), "WEAKENED")),
        ("RTL changed under a design claim", lambda d: mutate(f"{d}/{des['file']}", re.search(des["pattern"], read(root, des["file"]), re.M).group(0), "CHANGED")),
    ]
    for c in cfg.get("rtl_mutants", []):
        cases.append((c["name"], lambda d, c=c: mutate(f"{d}/{c['file']}", c["old"], c["new"])))
    files = {"info.yaml", "docs/progress.json", "README.md", CFG, OUT, pkg, unit, cfg["soc"]}
    files |= {cfg[k] for k in ("periph", "host") if cfg.get(k)}
    for s in cfg["sections"]:
        files |= {v["file"] for c in s["claims"] for v in c.get("verify", [])}
    files |= {c["file"] for c in cfg.get("rtl_mutants", [])}
    for s in cfg["sections"]:
        for c in s["claims"]:
            m = re.match(r"make -C (\S+) ", c.get("command", ""))
            if m:
                files.add(f"{m.group(1)}/Makefile")
    caught = 0
    for name, fn in cases:
        with tempfile.TemporaryDirectory() as d:
            for f in files:
                os.makedirs(os.path.dirname(os.path.join(d, f)) or d, exist_ok=True)
                shutil.copy(os.path.join(root, f), os.path.join(d, f))
            if check(d):
                raise SystemExit("mutant setup: the unmutated copy already fails --check")
            fn(d)
            got = check(d)
        ok = bool(got)
        caught += ok
        print(("  caught  " if ok else "  MISSED  ") + name + (f"  ({got[0]})" if ok else ""))
    print(f"datasheet mutants: {caught}/{len(cases)} caught")
    return caught == len(cases)


def main():
    root = os.getcwd()
    if "--mutants" in sys.argv:
        sys.exit(0 if mutants(root) else 1)
    if "--check" in sys.argv:
        bad = check(root)
        for b in bad:
            print("datasheet: " + b)
        cfg = json.loads(read(root, CFG))
        n = sum(len(s["claims"]) for s in cfg["sections"])
        print(f"datasheet: {n} claims checked, {len(bad)} problems")
        sys.exit(1 if bad else 0)
    cfg = json.loads(read(root, CFG))
    bad = claim_problems(root, cfg)
    if bad:
        for b in bad:
            print("datasheet: " + b)
        sys.exit(1)
    open(os.path.join(root, OUT), "w", encoding="utf-8").write(render(root))
    print(f"wrote {OUT}")


if __name__ == "__main__":
    main()
