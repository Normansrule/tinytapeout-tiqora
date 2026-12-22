#!/usr/bin/env python3
"""tapeout.py — one RTL core, many tape-out targets.

Shared, byte-identical in tiqora-skywater130 and tinytapeout-tiqora
(docs/shared_flow.sha256). Each repo describes its targets in targets/*.toml;
this tool turns them into LibreLane 3.0.14 configurations and carrier
wrappers, checks them, synthesises them against the real cell libraries,
times them at every corner and applies the signoff gates to a finished run.

  tapeout.py list                      the targets and what each one is
  tapeout.py check                     every rule below, on every target
  tapeout.py generate                  rewrite the generated files
  tapeout.py mutants                   break each rule once, confirm check fails
  tapeout.py rtl-mutants               break target RTL (targets/_mutants.toml),
                                       confirm the lockstep bench fails
  tapeout.py synth  TARGET --pdk-root DIR [--pdk-label TEXT]
                                       Yosys + the PDK's typical library
  tapeout.py sta    TARGET --pdk-root DIR
                                       OpenSTA on that netlist, every corner
  tapeout.py signoff TARGET METRICS.json [--stage core|wrapper]
                                       the gates, on a LibreLane run
  tapeout.py harden TARGET             run LibreLane (--dockerized) + gates,
                                       then gate-level lockstep on its netlist
  tapeout.py glsim  TARGET --pdk-root DIR [--netlist NL] [--mutants] [--xtrace]
                                       gate-level lockstep: the target's
                                       netlist (synth or LibreLane final/nl)
                                       on the PDK's cell models against the
                                       Tiny Tapeout RTL, every clock;
                                       --xtrace walks a mismatch's X back
  tapeout.py refresh-frames            re-extract frame port lists upstream
  tapeout.py report                    rewrite targets/STATUS.md

The rules `check` enforces (each one has a mutant in `mutants`):
  T1  every target file has the keys its kind needs, and names a known PDK
  T2  every non-Tiny-Tapeout target builds the same RTL core as the Tiny
      Tapeout target (info.yaml source_files minus its top)
  T3  the Tiny Tapeout target agrees with info.yaml and src/config.json
  T4  a carrier's pin map: pads exist, are not reserved, are used once,
      every macro port is connected, and the clock pad is an input
  T5  generated files (LibreLane configs, carrier RTL, user_defines.v,
      STATUS.md) match what this tool generates now
  T6  every LibreLane variable is a current LibreLane 3.0.14 name
      (librelane_vars.json, from the pinned wheel)
  T7  a generated wrapper's ports equal the pinned upstream frame's ports
  T8  synthesised cell area fits the die at the target's utilisation cap,
      when a synthesis result exists
  T9  a target's inherit_tt keys exist in src/config.json, are LibreLane
      names (or meta.substituting_steps), and are not also set by the
      target (one source per setting)
  T10 a target's substituting_steps (own or inherited) name steps of
      LibreLane's Classic flow, so the run inserts the step it means
  T11 a macro's [pnr_limits] (a place-and-route SDC, generated) are only
      tighter than the PDK's limits, and no SDC file is set by hand: the
      signoff STA always runs on LibreLane's SDC with the PDK limits
  T12 a carrier core's floorplan: the core lies inside the frame die, its
      row bands and logic box inside the core, its pin order names exactly
      the core's signal pins, and each pin sits opposite its frame pin, no
      further along the edge than the gap between core and die edge
  T13 a target's [lockstep] table (the bench and G7 for a feature build):
      only known keys; every feature define the target synthesises with
      ([design] defines) is also a bench define, so the reference RTL has
      the feature too; its extra RTL exists; its programs are built by
      test/Makefile prog; its netlist mutants are net-stuck:NET[i]
"""
from __future__ import annotations

import argparse
import collections
import copy
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path

FLOW = Path(__file__).resolve().parent
ROOT = FLOW.parent.parent
TARGETS = ROOT / "targets"
RESULTS = TARGETS / "results"
LIBRELANE_VERSION = "3.0.14"
# The step ids of LibreLane 3.0.14's Classic flow (librelane/flows/classic.py,
# Steps), which a target's substituting_steps may name (rule T10).
CLASSIC_STEPS = frozenset("""
Verilator.Lint Checker.LintTimingConstructs Checker.LintErrors Checker.LintWarnings Yosys.JsonHeader
Yosys.Synthesis Checker.YosysUnmappedCells Checker.YosysSynthChecks Checker.NetlistAssignStatements
OpenROAD.CheckSDCFiles OpenROAD.CheckMacroInstances OpenROAD.STAPrePNR OpenROAD.Floorplan
OpenROAD.DumpRCValues Odb.CheckMacroAntennaProperties Odb.SetPowerConnections Odb.ManualMacroPlacement
OpenROAD.CutRows OpenROAD.TapEndcapInsertion Odb.AddPDNObstructions OpenROAD.GeneratePDN
Odb.RemovePDNObstructions Odb.AddRoutingObstructions OpenROAD.GlobalPlacementSkipIO OpenROAD.IOPlacement
Odb.CustomIOPlacement Odb.ApplyDEFTemplate OpenROAD.GlobalPlacement Odb.WriteVerilogHeader
Checker.PowerGridViolations OpenROAD.STAMidPNR OpenROAD.RepairDesignPostGPL Odb.ManualGlobalPlacement
OpenROAD.DetailedPlacement OpenROAD.CTS OpenROAD.ResizerTimingPostCTS OpenROAD.GlobalRouting
OpenROAD.CheckAntennas OpenROAD.RepairDesignPostGRT Odb.DiodesOnPorts Odb.HeuristicDiodeInsertion
OpenROAD.RepairAntennas OpenROAD.ResizerTimingPostGRT OpenROAD.DetailedRouting Odb.RemoveRoutingObstructions
Checker.TrDRC Odb.ReportDisconnectedPins Checker.DisconnectedPins Odb.ReportWireLength Checker.WireLength
OpenROAD.FillInsertion Odb.CellFrequencyTables OpenROAD.RCX OpenROAD.STAPostPNR OpenROAD.IRDropReport
Magic.StreamOut KLayout.StreamOut KLayout.Render Magic.WriteLEF Odb.CheckDesignAntennaProperties
KLayout.XOR Checker.XOR Magic.DRC KLayout.DRC Checker.MagicDRC Checker.KLayoutDRC Magic.SpiceExtraction
Checker.IllegalOverlap Netgen.LVS Checker.LVS Yosys.EQY Checker.SetupViolations Checker.HoldViolations
Checker.MaxSlewViolations Checker.MaxCapViolations Misc.ReportManufacturability
""".split())
# inherit_tt may name this instead of a variable: the Tiny Tapeout config's
# meta.substituting_steps (extra or replaced flow steps), copied as a whole.
TT_STEPS_KEY = "meta.substituting_steps"
GENERATED = "GENERATED by syn/targets/tapeout.py from {src}. Do not edit; run `python3 syn/targets/tapeout.py generate`."


# --------------------------------------------------------------------------
# loading
# --------------------------------------------------------------------------

def load_toml(p: Path) -> dict:
    with open(p, "rb") as f:
        return tomllib.load(f)


def load_world() -> dict:
    """Everything check() looks at, as plain data, so mutants can edit it."""
    targets = {}
    for p in sorted(TARGETS.glob("*.toml")):
        if p.name.startswith("_"):      # _mutants.toml and other non-targets
            continue
        t = load_toml(p)
        t["_file"] = str(p.relative_to(ROOT))
        t["_stem"] = p.stem
        targets[p.stem] = t
    world = {
        "pdks": load_toml(FLOW / "pdks.toml"),
        "frames": load_toml(FLOW / "frames.toml"),
        "frame_ports": json.loads((FLOW / "frames.json").read_text())
                       if (FLOW / "frames.json").exists() else {},
        "ll_vars": json.loads((FLOW / "librelane_vars.json").read_text()),
        "targets": targets,
        "info": parse_info_yaml(ROOT / "info.yaml"),
        "tt_config": json.loads((ROOT / "src" / "config.json").read_text()),
        "results": {},
        "files": {},          # path -> text overrides (mutants)
    }
    if RESULTS.is_dir():
        for p in sorted(RESULTS.glob("*.json")):
            world["results"][p.stem] = json.loads(p.read_text())
    return world


def parse_info_yaml(p: Path) -> dict:
    """The few fields of info.yaml this tool needs, without a YAML library."""
    out = {"source_files": []}
    in_src = False
    for line in p.read_text().splitlines():
        s = line.split("#", 1)[0].rstrip()
        m = re.match(r"\s+(top_module|tiles|clock_hz):\s*\"?([^\"]+)\"?\s*$", s)
        if m:
            out[m.group(1)] = m.group(2).strip()
            in_src = False
            continue
        if re.match(r"\s+source_files:\s*$", s):
            in_src = True
            continue
        if in_src:
            m = re.match(r"\s+-\s*\"?([^\"]+)\"?\s*$", s)
            if m:
                out["source_files"].append(m.group(1).strip())
            elif s.strip():
                in_src = False
    return out


def read_file(world: dict, rel: str) -> str | None:
    if rel in world["files"]:
        return world["files"][rel]
    p = ROOT / rel
    return p.read_text() if p.exists() else None


# --------------------------------------------------------------------------
# small helpers
# --------------------------------------------------------------------------

def tt_target(world: dict) -> dict:
    tts = [t for t in world["targets"].values() if t.get("kind") == "tinytapeout"]
    if len(tts) != 1:
        raise SystemExit("exactly one target must have kind = \"tinytapeout\"")
    return tts[0]


def core_sources(world: dict) -> list[str]:
    """The shared RTL core: the Tiny Tapeout source list minus its top."""
    info = world["info"]
    top = info.get("top_module", "")
    out = []
    for f in info["source_files"]:
        text = read_file(world, f"src/{f}") or ""
        if re.search(rf"^\s*module\s+{re.escape(top)}\b", text, re.M):
            continue
        out.append(f"src/{f}")
    return out


def target_sources(world: dict, t: dict) -> list[str]:
    files = list(core_sources(world))
    files += t.get("design", {}).get("files", [])
    if t.get("kind") == "carrier":
        files.append(core_rtl_path(t))
    return files


def core_rtl_path(t: dict) -> str:
    return f"src/targets/{t['carrier']['core']}.sv"


def wrapper_rtl_path(world: dict, t: dict) -> str:
    return f"src/targets/{world['frames'][t['carrier']['frame']]['module']}.sv"


def bit(sig: str) -> tuple[str, int | None]:
    m = re.fullmatch(r"([A-Za-z_][A-Za-z0-9_]*)(?:\[(\d+)\])?", sig.strip())
    if not m:
        raise ValueError(f"bad signal name {sig!r}")
    return m.group(1), (int(m.group(2)) if m.group(2) is not None else None)


def pad_count(world: dict, frame: str) -> int:
    fr = world["frames"][frame]
    for p in world["frame_ports"][frame]["ports"]:
        if p["name"] == fr["pad_in"]:
            return p["msb"] - p["lsb"] + 1
    raise KeyError(frame)


def pin_role(pin: dict) -> str:
    if "in" in pin and "out" in pin:
        return "io"
    if "out" in pin:
        return "out"
    return "in"


def clock_pad(t: dict) -> int | None:
    m = re.fullmatch(r"pad\s+(\d+)", t["carrier"]["clock"])
    return int(m.group(1)) if m else None


# --------------------------------------------------------------------------
# macro ports (from Yosys, exact)
# --------------------------------------------------------------------------

_PORT_CACHE: dict = {}


def module_ports(world: dict, files: list[str], top: str, defines=()) -> dict:
    """{name: (direction, width)} of `top`, elaborated by Yosys."""
    key = (tuple(files), top, tuple(defines),
           tuple((f, read_file(world, f)) for f in files if f in world["files"]))
    if key in _PORT_CACHE:
        return _PORT_CACHE[key]
    yosys = shutil.which("yosys") or shutil.which("yowasp-yosys")
    if not yosys:
        raise SystemExit("yosys is needed to read port lists (apt install yosys)")
    with tempfile.TemporaryDirectory(dir=ROOT) as td:
        reads = []
        for f in files:
            src = ROOT / f
            if f in world["files"]:
                src = Path(td) / Path(f).name
                src.write_text(world["files"][f])
            d = " ".join(f"-D{x}" for x in defines)
            reads.append(f"read_verilog -sv {d} {os.path.relpath(src, ROOT)}")
        out = os.path.relpath(Path(td) / "ports.json", ROOT)
        script = "; ".join(reads + [f"hierarchy -top {top}", "proc", f"write_json {out}"])
        r = subprocess.run([yosys, "-q", "-p", script], cwd=ROOT,
                           capture_output=True, text=True)
        if r.returncode:
            raise RuntimeError(f"yosys could not elaborate {top}:\n{r.stderr[-2000:]}")
        js = json.loads((Path(td) / "ports.json").read_text())
    ports = {n: (p["direction"], len(p["bits"]))
             for n, p in js["modules"][top]["ports"].items()}
    _PORT_CACHE[key] = ports
    return ports


# --------------------------------------------------------------------------
# generators
# --------------------------------------------------------------------------

def gen_core_rtl(world: dict, t: dict) -> str:
    """The carrier's hard macro: frame-native pins around the plain macro.

    Every inversion and constant lives here, inside the macro, because the
    frame wrappers are elaborated without standard cells."""
    c = t["carrier"]
    fr = world["frames"][c["frame"]]
    n = pad_count(world, c["frame"])
    macro_files = core_sources(world) + t["design"].get("files", [])
    mports = module_ports(world, macro_files, c["macro"])
    pins = sorted(c["pins"], key=lambda p: p["pad"])
    cpad = clock_pad(t)
    openframe = "pad_dm" in fr

    L = [f"// {c['core']}.sv — {GENERATED.format(src=t['_file'])}",
         "//",
         f"// {t['summary']}",
         f"// Frame: {fr['description']}, {fr['repo']} at {fr['commit'][:7]}.",
         "//",
         "//   pad  role  signal",
         ]
    if cpad is not None:
        L.append(f"//   {cpad:>3}  in    clock")
    for p in pins:
        role = pin_role(p)
        desc = p.get("in", "") if role == "in" else p["out"]
        if role == "io":
            desc = f"{p['out']} / {p['in']}"
        if "oe" in p:
            desc += f" (enable {p['oe']})"
        L.append(f"//   {p['pad']:>3}  {role:<4}  {desc}")
    L += ["`default_nettype none", "", f"module {c['core']} (",
          "`ifdef USE_POWER_PINS",
          f"    inout  wire        {fr['power']['vdd']},",
          f"    inout  wire        {fr['power']['gnd']},",
          "`endif"]
    decl = [f"    input  wire        {s}" for s in fr["core_inputs"]]
    decl.append(f"    input  wire [{n-1}:0] {fr['pad_in']}")
    decl.append(f"    output wire [{n-1}:0] {fr['pad_out']}")
    decl.append(f"    output wire [{n-1}:0] {fr['pad_oeb']}")
    if openframe:
        decl += [f"    output wire [{n-1}:0] gpio_inp_dis",
                 f"    output wire [{n-1}:0] gpio_dm2",
                 f"    output wire [{n-1}:0] gpio_dm1",
                 f"    output wire [{n-1}:0] gpio_dm0"]
        decl += [f"    output wire [{n-1}:0] {z}" for z in fr.get("core_zero", [])]
    L.append(",\n".join(decl))
    L.append(");")

    # wires for every macro port
    clk_sig = f"{fr['pad_in']}[{cpad}]" if cpad is not None else c["clock"]
    terms = []
    for term in c["reset_n"]:
        inv = term.startswith("!")
        terms.append(("~" if inv else "") + term.lstrip("!"))
    L.append("")
    L.append("    // the macro's pins, prefixed m_ so they cannot clash with frame names")
    for name, (d, w) in mports.items():
        if name in ("clk", "rst_n"):
            continue
        rng = f"[{w-1}:0] " if w > 1 else ""
        L.append(f"    wire {rng}m_{name};")
    L.append(f"    wire m_rst_n = {' & '.join(terms)};")
    L.append("")
    L.append(f"    {c['macro']} u_macro (")
    L.append("`ifdef USE_POWER_PINS")
    L.append(f"        .vccd1({fr['power']['vdd']}),")
    L.append(f"        .vssd1({fr['power']['gnd']}),")
    L.append("`endif")
    conns = []
    for name in mports:
        if name == "clk":
            conns.append(f"        .clk({clk_sig})")
        else:
            conns.append(f"        .{name}(m_{name})")
    L.append(",\n".join(conns))
    L.append("    );")
    L.append("")

    used = {p["pad"]: p for p in pins}
    if cpad is not None:
        used[cpad] = {"pad": cpad, "in": None}
    unused_in = []
    for pad in range(n):
        p = used.get(pad)
        pi, po, po_e = fr["pad_in"], fr["pad_out"], fr["pad_oeb"]
        reads_pad = pad == cpad or (p is not None and bool(p.get("in")))
        if not reads_pad:
            unused_in.append(f"{pi}[{pad}]")
        if p is None:
            role = "unused"
            out, oeb = "1'b0", "1'b1"
        else:
            role = pin_role(p) if p.get("in", "") is not None else "in"
            m = lambda sig: "m_" + sig
            if role == "out" and "oe" in p:
                out, oeb = m(p["out"]), f"~{m(p['oe'])}"
            elif role == "out":
                out, oeb = m(p["out"]), "1'b0"
            elif role == "io":
                out, oeb = m(p["out"]), f"~{m(p['oe'])}"
            else:
                out, oeb = "1'b0", "1'b1"
            if p.get("in"):
                L.append(f"    assign {m(p['in'])} = {pi}[{pad}];")
        L.append(f"    assign {po}[{pad}] = {out};")
        L.append(f"    assign {po_e}[{pad}] = {oeb};")
        if openframe:
            key = "out" if (role == "out") else role
            dm = fr["pad_dm"][key]
            L.append(f"    assign {{gpio_dm2[{pad}], gpio_dm1[{pad}], gpio_dm0[{pad}]}} = 3'b{dm:03b};")
            L.append(f"    assign gpio_inp_dis[{pad}] = 1'b{fr['pad_inp_dis'][key]};")
    for z in fr.get("core_zero", []) if openframe else []:
        L.append(f"    assign {z} = {n}'b0;")
    L.append("")
    if unused_in:
        L.append("    wire _unused = &{1'b0, " + ", ".join(unused_in) + ", 1'b0};")
    L.append(f"endmodule : {c['core']}")
    return "\n".join(L) + "\n"


def frame_port_decl(world: dict, frame: str) -> list[str]:
    fp = world["frame_ports"][frame]
    lines, power = [], []
    for p in fp["ports"]:
        rng = f"[{p['msb']}:{p['lsb']}] " if p["msb"] != p["lsb"] or p.get("vector") else ""
        s = f"    {p['dir']:<6} wire {rng}{p['name']}"
        (power if p.get("power") else lines).append(s)
    return power, lines


def gen_wrapper_rtl(world: dict, t: dict) -> str:
    """The fixed frame wrapper: wiring only, exactly the upstream ports."""
    c = t["carrier"]
    fr = world["frames"][c["frame"]]
    fp = world["frame_ports"][c["frame"]]
    power, sig = frame_port_decl(world, c["frame"])
    L = [f"// {fr['module']}.sv — {GENERATED.format(src=t['_file'])}",
         "//",
         f"// The fixed {c['frame']} wrapper ({fr['repo']} {fr['file']} at {fr['commit'][:7]}),",
         f"// with {c['core']} as its only content. Wiring only: the frame flow",
         "// elaborates this level without standard cells.",
         "//",
         "// The port list is the frame's and cannot change, so frame inputs this",
         "// design does not read and frame outputs it does not drive are expected:",
         "// the waivers below cover exactly those two lint classes, in this file.",
         "`default_nettype none", "",
         "/* verilator lint_off UNUSEDSIGNAL */",
         "/* verilator lint_off UNUSEDPARAM */",
         "/* verilator lint_off UNDRIVEN */"]
    head = f"module {fr['module']}"
    if fp.get("params"):
        head += f" #({fp['params']})"
    L.append(head + " (")
    L.append("`ifdef USE_POWER_PINS")
    L.append(",\n".join(power) + ",")
    L.append("`endif")
    L.append(",\n".join(sig))
    L.append(");")
    n = pad_count(world, c["frame"])
    conns = []
    conns.append("`ifdef USE_POWER_PINS")
    conns.append(f"        .{fr['power']['vdd']}({fr['power']['vdd']}),")
    conns.append(f"        .{fr['power']['gnd']}({fr['power']['gnd']}),")
    conns.append("`endif")
    body = [f"        .{s}({s})" for s in fr["core_inputs"]]
    body += [f"        .{fr['pad_in']}({fr['pad_in']})",
             f"        .{fr['pad_out']}({fr['pad_out']})",
             f"        .{fr['pad_oeb']}({fr['pad_oeb']})"]
    if "pad_dm" in fr:
        body += ["        .gpio_inp_dis(gpio_inp_dis)", "        .gpio_dm2(gpio_dm2)",
                 "        .gpio_dm1(gpio_dm1)", "        .gpio_dm0(gpio_dm0)"]
        body += [f"        .{z}({z})" for z in fr.get("core_zero", [])]
    L.append(f"    {c['core']} {c['instance']} (")
    L += conns
    L.append(",\n".join(body))
    L.append("    );")
    for s in fr.get("loopback_zero", []):
        L.append(f"    assign {s} = gpio_loopback_zero;")
    L.append(f"endmodule : {fr['module']}")
    L.append("/* verilator lint_on UNDRIVEN */")
    L.append("/* verilator lint_on UNUSEDPARAM */")
    L.append("/* verilator lint_on UNUSEDSIGNAL */")
    L.append("`default_nettype wire")
    return "\n".join(L) + "\n"


def gen_user_defines(world: dict, t: dict) -> str:
    c = t["carrier"]
    fr = world["frames"][c["frame"]]
    n = pad_count(world, c["frame"])
    used = {p["pad"]: pin_role(p) for p in c["pins"]}
    for p in c["pins"]:
        if pin_role(p) == "out" and "oe" in p:
            used[p["pad"]] = "io"
    L = [f"// user_defines.v — {GENERATED.format(src=t['_file'])}",
         "//",
         "// Power-on mode of each Caravel GPIO for this design. Copy over",
         "// caravel_user_project/verilog/rtl/user_defines.v; the mode values",
         "// are that file's own definitions.",
         "`default_nettype none", "`ifndef __USER_DEFINES_H", "`define __USER_DEFINES_H", ""]
    up = Path(__file__).parent / "caravel_gpio_modes.vh"
    L.append(up.read_text().rstrip())
    L.append("")
    for pad in range(fr["gpio_mode_first"], n):
        mode = fr["gpio_modes"][used.get(pad, "unused")]
        L.append(f"`define USER_CONFIG_GPIO_{pad}_INIT{' ' * (3 - len(str(pad)))}`{mode}")
    L += ["", "`endif // __USER_DEFINES_H"]
    return "\n".join(L) + "\n"


def core_pin_names(world: dict, t: dict) -> list[str]:
    """Every signal pin of a carrier core, bit by bit, under the frame's own
    pin names: the wrapper joins each one to the frame pin of that name."""
    c = t["carrier"]
    fr = world["frames"][c["frame"]]
    n = pad_count(world, c["frame"])
    buses = [fr["pad_in"], fr["pad_out"], fr["pad_oeb"]]
    if "pad_dm" in fr:
        buses += ["gpio_inp_dis", "gpio_dm2", "gpio_dm1", "gpio_dm0"] + fr.get("core_zero", [])
    return list(fr["core_inputs"]) + [f"{b}[{i}]" for b in buses for i in range(n)]


def io_slots(pdk: dict, side: str, length_um: float, trim: bool = True) -> tuple[float, float, int]:
    """(first, pitch, count) of the pin slots LibreLane's custom IO placer
    (scripts/odbpy/io_place.py) offers on one side of a die, in um from the
    side's low end: every k-th routing track of the side's pin layer,
    k = ceil(minimum pin distance / track pitch), the minimum being pin width
    (thickness multiple x layer width) plus layer spacing. The tracks are
    OpenROAD's make_tracks (ifp InitFloorplan::makeTracks): offset, then
    every pitch, dropping a first or last track whose wire would leave the
    die (trim=False: without that, as older OpenROAD did). Integer
    nanometres throughout, as in the database."""
    io = pdk["io_pins"]
    lay = io["h" if side in "WE" else "v"]
    off, pitch = (round(v * 1000) for v in lay["track"])
    half = round(lay["width"] * 1000) // 2
    length = round(length_um * 1000)
    count = (length - off) // pitch + 1
    origin = off
    if trim and origin - half < 0:
        origin += pitch
        count -= 1
    if trim and origin + (count - 1) * pitch + half > length:
        count -= 1
    min_d = round(io["thickness_mult"] * lay["width"] * 1000) + round(lay["spacing"] * 1000)
    k = -(-min_d // pitch)
    return origin / 1000, pitch * k / 1000, -(-count // k)


def core_pin_plan(world: dict, t: dict) -> dict:
    """Where each carrier-core pin goes: {side: geometry + [(pin, slot)]},
    so that every core pin sits opposite the frame pin it is wired to. The
    wrapper is wiring only, so the wire between the two is all the frame
    level adds to a pad net; with the core filling the frame that wire is
    the gap between macro edge and die edge.

    LibreLane places the entries of a side, in the order given, at equally
    spaced slots; an entry `$N` reserves N places. With E entries on S
    slots the step is S // E slots and entry j lands at slot
    (S - step * (E - 1) - 1) // 2 + j * step (io_place.py,
    equally_spaced_sequence). E is chosen so that the step is the
    target's pin_pitch_um."""
    c = t["carrier"]
    pdk = world["pdks"][t["pdk"]]
    fpins = world["frame_ports"][c["frame"]]["pins"]
    w, h = t["floorplan"]["die_um"]
    lx, ly = c["location_um"]
    plan = {}
    by_side = {}
    for name in core_pin_names(world, t):
        side, pos = fpins[name]
        by_side.setdefault(side, []).append((pos - (ly if side in "WE" else lx), name))
    for side in "WENS":
        length = h if side in "WE" else w
        first, slot, count = io_slots(pdk, side, length)
        want = max(1, round(t["floorplan"]["pin_pitch_um"] / slot))
        n_ent = count // want - 2
        step = count // n_ent
        start = (count - (step * (n_ent - 1) + 1)) // 2
        f2, _, c2 = io_slots(pdk, side, length, trim=False)
        if (f2, c2 // n_ent, (c2 - (c2 // n_ent * (n_ent - 1) + 1)) // 2) != (first, step, start):
            raise SystemExit(f"{t['name']}: die side {side} of {length} um puts the core pins "
                             "where they depend on OpenROAD's track trimming; change the die size")
        rows, last = [], -1
        for pos, name in sorted(by_side.get(side, [])):
            j = round((pos - first - start * slot) / (step * slot))
            j = min(max(j, last + 1, 0), n_ent - 1)
            if j <= last:
                raise SystemExit(f"{t['name']}: no free pin slot on side {side} for {name}")
            rows.append((name, j))
            last = j
        plan[side] = {"pins": rows, "entries": n_ent, "first": first, "slot": slot,
                      "step": step, "start": start}
    return plan


def core_pin_positions(plan: dict, lx: float, ly: float) -> dict:
    """{pin: (side, position along the frame edge, um)} as planned."""
    out = {}
    for side, p in plan.items():
        off = ly if side in "WE" else lx
        for name, j in p["pins"]:
            out[name] = (side, round(off + p["first"] + (p["start"] + j * p["step"]) * p["slot"], 3))
    return out


def gen_pin_order(world: dict, t: dict) -> str:
    """The IO_PIN_ORDER_CFG text. LibreLane's parser (ioplace_parser) has
    no comment syntax, so the file holds sides, regexes and $N only."""
    plan = core_pin_plan(world, t)
    L = []
    for side in "WENS":
        p = plan[side]
        L.append(f"#{side}")
        last = -1
        for name, j in p["pins"]:
            if j - last > 1:
                L.append(f"${j - last - 1}")
            L.append(re.escape(name))
            last = j
        if p["entries"] - 1 - last > 0:
            L.append(f"${p['entries'] - 1 - last}")
    return "\n".join(L) + "\n"


def parse_pin_order(text: str) -> dict:
    """{side: [(pin, entry index)]} and {side: entry count} back from a pin
    order file, read the way ioplace_parser reads it."""
    out, n, side = {}, {}, None
    for tok in text.split():
        if re.fullmatch(r"#[NEWS]", tok):
            side = tok[1]
            out[side], n[side] = [], 0
        elif re.fullmatch(r"\$\d+", tok):
            n[side] += int(tok[1:])
        else:
            out[side].append((re.sub(r"\\(.)", r"\1", tok), n[side]))
            n[side] += 1
    return out, n


def pin_order_positions(world: dict, t: dict, text: str) -> dict:
    """{pin: (side, position along the frame edge, um)} where LibreLane
    puts the pins of a pin order file on the core (io_place.py), read from
    the file itself rather than from the plan that wrote it."""
    pdk = world["pdks"][t["pdk"]]
    w, h = t["floorplan"]["die_um"]
    lx, ly = t["carrier"]["location_um"]
    pins, n = parse_pin_order(text)
    out = {}
    for side, rows in pins.items():
        first, slot, count = io_slots(pdk, side, h if side in "WE" else w)
        step = count // n[side]
        start = (count - (step * (n[side] - 1) + 1)) // 2
        off = ly if side in "WE" else lx
        for name, j in rows:
            out[name] = (side, round(off + first + (start + j * step) * slot, 3))
    return out


def row_obstructions(t: dict) -> list[list[float]]:
    """FP_OBSTRUCTIONS for a core that fills its frame: standard-cell rows
    only in full-width horizontal bands ([floorplan] row_bands_um = [pitch,
    height], one band at the bottom of each pitch and one along the top
    edge) and in the logic box ([floorplan] logic_box_um, x0 y0 x1 y1).
    The die then needs fill and tap cells on a fraction of its area, no
    point is more than half a pitch from a row, and every row crosses the
    core's vertical power stripes, so no row is left unpowered. Each gap
    between bands is one obstruction, cut around the logic box."""
    fp = t["floorplan"]
    if "row_bands_um" not in fp:
        return []
    pitch, band = fp["row_bands_um"]
    w, h = fp["die_um"]
    bx0, by0, bx1, by1 = fp["logic_box_um"]
    gaps, y = [], 0.0
    while y + band < h - band:
        gaps.append((y + band, min(y + pitch, h - band)))
        y += pitch
    out = []
    for y0, y1 in gaps:
        if y1 <= by0 or by1 <= y0:
            out.append([0, y0, w, y1])
            continue
        out += [[0, y0, bx0, y1], [bx1, y0, w, y1]]
        if by0 > y0:
            out.append([bx0, y0, bx1, by0])
        if by1 < y1:
            out.append([bx0, by1, bx1, y1])
    return [[round(v, 3) for v in r] for r in out if r[2] > r[0] and r[3] > r[1]]


def soft_obstructions(t: dict) -> list[list[float]]:
    """PL_SOFT_OBSTRUCTIONS for a core that fills its frame: everything but
    the logic box. Global placement then puts the logic in the box, where
    its own paths stay short; without this it spread the cells over the
    whole die, towards the pins (Serial targets run 50748843812: 11.4 m of
    wire, 27,650 repair buffers, flop-to-flop setup -37 ns). Repair
    buffers, tie cells and the clock tree may still use the bands."""
    w, h = t["floorplan"]["die_um"]
    bx0, by0, bx1, by1 = t["floorplan"]["logic_box_um"]
    out = [[0, 0, w, by0], [0, by1, w, h], [0, by0, bx0, by1], [bx1, by0, w, by1]]
    return [[round(v, 3) for v in r] for r in out if r[2] > r[0] and r[3] > r[1]]


def ll_common(world: dict, t: dict, design: str, die: list, files: list[str]) -> dict:
    pdk = world["pdks"][t["pdk"]]
    d = t["design"]
    cfg = {
        "//": GENERATED.format(src=t["_file"]),
        "DESIGN_NAME": design,
        "VERILOG_FILES": [f"dir::../../{f}" for f in files],
        "CLOCK_PORT": d.get("clock_port", "clk"),
        "CLOCK_PERIOD": d["clock_period_ns"],
        "IO_DELAY_CONSTRAINT": d.get("io_delay_pct", 20),
        "FP_SIZING": "absolute",
        "DIE_AREA": [0, 0, die[0], die[1]],
        "PL_TARGET_DENSITY_PCT": t["floorplan"]["density_pct"],
        "VDD_NETS": [t.get("power", pdk["default_power"])["vdd"]],
        "GND_NETS": [t.get("power", pdk["default_power"])["gnd"]],
        "RUN_LINTER": 1,
        "RUN_MAGIC_DRC": 1,
        "RUN_KLAYOUT_DRC": 1,
        "RUN_LVS": 1,
    }
    steps = target_steps(world, t)
    if steps:
        cfg["meta"] = {"version": 1, "flow": "Classic", "substituting_steps": steps}
    if t.get("pnr_limits"):
        # gen_pnr_sdc. Without SIGNOFF_SDC_FILE LibreLane's signoff STA would
        # read the place-and-route SDC too (measured: exp-mac-ge, run
        # 50752563250, signoff limit 2.0 ns), so signoff is pinned to
        # LibreLane's own base.sdc and the PDK limits.
        cfg["PNR_SDC_FILE"] = "dir::pnr.sdc"
        cfg["SIGNOFF_SDC_FILE"] = "dir::signoff.sdc"
    cfg.update(pdk.get("librelane", {}))   # PDK settings LibreLane lacks
    cfg.update(inherited_tt(world, t))
    cfg.update(t.get("librelane", {}))
    add_design_defines(cfg, t)
    return cfg


def add_design_defines(cfg: dict, t: dict) -> None:
    """A target's own feature defines ([design] defines, e.g. TIQORA_MODES)
    go after the VERILOG_DEFINES it inherits or sets, so a target can add a
    feature to the Tiny Tapeout build's defines without copying them."""
    extra = t.get("design", {}).get("defines", [])
    if extra:
        v = cfg.get("VERILOG_DEFINES")
        have = list(v) if isinstance(v, list) else ([] if v is None else [v])
        cfg["VERILOG_DEFINES"] = have + [d for d in extra if d not in have]


def target_steps(world: dict, t: dict) -> dict:
    """The flow-step changes a target's LibreLane run makes (config meta
    substituting_steps): the Tiny Tapeout ones when inherit_tt names
    meta.substituting_steps, else the target's own [substituting_steps]."""
    if TT_STEPS_KEY in t.get("inherit_tt", []):
        return dict(world["tt_config"].get("meta", {}).get("substituting_steps", {}))
    return dict(t.get("substituting_steps", {}))


PNR_LIMIT_KEYS = {"max_transition_ns": ("max_transition_ns", "set_max_transition"),
                  "max_capacitance_pf": ("max_capacitance_pf", "set_max_capacitance")}


def gen_pnr_sdc(world: dict, t: dict) -> str:
    """A place-and-route SDC: LibreLane's own base.sdc, then the target's
    [pnr_limits], which may only be tighter than the PDK's limits (rule T11).
    The resizer repairs against estimated wire loads; the signoff STA,
    which runs on extracted ones with LibreLane's SDC and the PDK limits,
    is unchanged."""
    lim = t["pnr_limits"]
    pdk_lim = world["pdks"][t["pdk"]]["limits"]
    L = [f"# {GENERATED.format(src=t['_file'])}",
         "# Place and route only. Signoff STA uses LibreLane's base.sdc with the",
         "# PDK limits (" + ", ".join(f"{k} {pdk_lim[v[0]]:g}" for k, v in PNR_LIMIT_KEYS.items()) + ").",
         "source $::env(SCRIPTS_DIR)/base.sdc"]
    for k, (_, cmd) in PNR_LIMIT_KEYS.items():
        if k in lim:
            L.append(f"{cmd} {lim[k]:g} [current_design]")
    return "\n".join(L) + "\n"


def inherited_tt(world: dict, t: dict) -> dict:
    """The Tiny Tapeout settings a target takes over (its inherit_tt list),
    copied from src/config.json so each one has a single source. A dir::
    path there is relative to src/; the target's config lives two levels
    below the root, so the path is rewritten to reach the same file."""
    out = {}
    for k in t.get("inherit_tt", []):
        if k == TT_STEPS_KEY:
            continue                       # target_steps() copies it
        v = world["tt_config"].get(k)
        if isinstance(v, str) and v.startswith("dir::"):
            v = "dir::../../src/" + v[len("dir::"):]
        out[k] = v
    return out


def gen_configs(world: dict, t: dict) -> dict[str, str]:
    """{relative path: text} of every LibreLane config the target needs."""
    k = t["kind"]
    out = {}
    if k == "macro":
        cfg = ll_common(world, t, t["design"]["top"], t["floorplan"]["die_um"],
                        target_sources(world, t))
        out[f"targets/{t['_stem']}/config.json"] = json.dumps(cfg, indent=4) + "\n"
        if t.get("pnr_limits"):
            out[f"targets/{t['_stem']}/pnr.sdc"] = gen_pnr_sdc(world, t)
            out[f"targets/{t['_stem']}/signoff.sdc"] = (
                f"# {GENERATED.format(src=t['_file'])}\n"
                "# Signoff: LibreLane's base.sdc as it is, with the PDK limits.\n"
                "source $::env(SCRIPTS_DIR)/base.sdc\n")
    elif k == "carrier":
        c = t["carrier"]
        fr = world["frames"][c["frame"]]
        tc = dict(t)
        tc["power"] = fr["power"]
        core = ll_common(world, tc, c["core"], t["floorplan"]["die_um"],
                         target_sources(world, t))
        if clock_pad(t) is not None:
            core["CLOCK_PORT"] = f"{fr['pad_in']}[{clock_pad(t)}]"
        else:
            core["CLOCK_PORT"] = c["clock"]
        if "pins" in world["frame_ports"].get(c["frame"], {}):
            core["IO_PIN_ORDER_CFG"] = "dir::pin_order.cfg"
            core["ERRORS_ON_UNMATCHED_IO"] = "both"
            out[f"targets/{t['_stem']}/pin_order.cfg"] = gen_pin_order(world, t)
        obs = row_obstructions(t)
        if obs:
            core["FP_OBSTRUCTIONS"] = obs
            core["PL_SOFT_OBSTRUCTIONS"] = soft_obstructions(t)
            # Routability-driven global placement diverged (GPL-0305) on
            # every Caravel core tried with the logic held in a box
            # (exp-grt runs 50770386631, 50782972550, 50770524775); without
            # it, a sparse box routes with 0 overflow (exp-grt run
            # 50782972550: 0 at 800 um and density 30)
            core["PL_ROUTABILITY_DRIVEN"] = False
            # With the default step bound (1.05) global placement diverged
            # with a fifth of the cell area still overlapping (Tiqora
            # Caravel: GPL-0323, reverted to overflow 0.198; Openframe
            # reverted to iteration 307), and detailed routing then faced
            # 12,763 violations in the clumps (targets run 50785011040).
            # At 1.02 both cores converge to overflow 0.10, Caravel with
            # 2.7 times less HPWL (exp-gpl run 50880956383).
            core["PL_MAX_PHI_COEFFICIENT"] = 1.02
            # The cells that wire to pins on one side gather at that side
            # of the box, where met1 pin access runs out: 585 violations
            # after the first three detailed-routing iterations of the
            # Tiqora Openframe core, 249 with 4 sites of placement padding,
            # 43 with padding at density 20 (exp-drt run 50887897092)
            core["GPL_CELL_PADDING"] = 4
            core["DPL_CELL_PADDING"] = 2
            # a buffer that repair puts on a long wire is legalised into a
            # band, at most half a band pitch away
            core["PL_MAX_DISPLACEMENT_Y"] = t["floorplan"]["row_bands_um"][0]
            # The clock pin is at the die edge and the clock root buffer in
            # the box: unbuffered, that wire failed max cap (0.296 pF) and
            # max slew (1.51 ns at the root buffer) in every corner (Tiqora
            # Caravel, targets run 50883964921). Repair cuts it into pieces
            # of at most 400 um, about 0.08 pF of met3 each.
            core["CTS_CLK_MAX_WIRE_LENGTH"] = 400
            # In the wrapper, five pad inputs failed the met3 antenna ratio
            # (1.25 to 1.30 of 400) at core pins with no diode (same run);
            # a diode on each core input gives the pin diffusion area.
            core["DIODE_ON_PORTS"] = "in"
        out[f"targets/{t['_stem']}/core.json"] = json.dumps(core, indent=4) + "\n"
        run = "dir::runs/core/final"
        cc = c["core"]
        wr = {
            "//": GENERATED.format(src=t["_file"]),
            "DESIGN_NAME": fr["module"],
            "VERILOG_FILES": [f"dir::../../{wrapper_rtl_path(world, t)}"],
            "CLOCK_PORT": core["CLOCK_PORT"] if clock_pad(t) is None else f"{fr['pad_in']}[{clock_pad(t)}]",
            "CLOCK_NET": f"{c['instance']}.u_macro.clk",
            "CLOCK_PERIOD": t["design"]["clock_period_ns"],
            "FP_SIZING": "absolute",
            "DIE_AREA": [0, 0, fr["die_um"][0], fr["die_um"][1]],
            "FP_DEF_TEMPLATE": f"dir::../.upstream/{template_def_name(c['frame'], fr)}",
            "SYNTH_ELABORATE_ONLY": 1,
            "VERILOG_POWER_DEFINE": "USE_POWER_PINS",
            "VDD_NETS": fr["wrapper_vdd_nets"],
            "GND_NETS": fr["wrapper_gnd_nets"],
            "PDN_MACRO_CONNECTIONS": [f"{c['instance']} {fr['power']['vdd']} {fr['power']['gnd']} {fr['power']['vdd']} {fr['power']['gnd']}"],
            "MACROS": {cc: {
                "gds": [f"{run}/gds/{cc}.gds"],
                "lef": [f"{run}/lef/{cc}.lef"],
                "nl": [f"{run}/nl/{cc}.nl.v"],
                "pnl": [f"{run}/pnl/{cc}.pnl.v"],
                "spef": {f"{rc}_*": [f"{run}/spef/{rc}/{cc}.{rc}.spef"] for rc in ("min", "nom", "max")},
                # Timing models the core's signoff STA wrote (LibreLane 3.0.14
                # STAPostPNR: final/lib/<corner>/<design>__<corner>.lib). Without
                # them the resizer black-boxes the macro and cannot size the
                # wires from its pins to the pads.
                "lib": {cn: [f"{run}/lib/{cn}/{cc}__{cn}.lib"] for cn in world["pdks"][t["pdk"]]["corners"]},
                "instances": {c["instance"]: {"location": c["location_um"], "orientation": "N"}},
            }},
            "RUN_CTS": 0,
            "RUN_FILL_INSERTION": 0,
            "RUN_TAP_ENDCAP_INSERTION": 0,
            "PDN_ENABLE_RAILS": 0,
            "RUN_LINTER": 0,
            "RUN_MAGIC_DRC": 1,
            "RUN_KLAYOUT_DRC": 1,
            "RUN_LVS": 1,
            "MAGIC_ZEROIZE_ORIGIN": 0,
        }
        wr.update(fr["wrapper_librelane"])
        wr.update(t.get("wrapper_librelane", {}))
        out[f"targets/{t['_stem']}/wrapper.json"] = json.dumps(wr, indent=4) + "\n"
    return out


def generated_files(world: dict) -> dict[str, str]:
    out = {}
    for t in world["targets"].values():
        out.update(gen_configs(world, t))
        if t.get("kind") == "carrier":
            out[core_rtl_path(t)] = gen_core_rtl(world, t)
            out[wrapper_rtl_path(world, t)] = gen_wrapper_rtl(world, t)
            if "gpio_modes" in world["frames"][t["carrier"]["frame"]]:
                out[f"targets/{t['_stem']}/user_defines.v"] = gen_user_defines(world, t)
    out["targets/STATUS.md"] = gen_status(world)
    return out


# --------------------------------------------------------------------------
# status page
# --------------------------------------------------------------------------

def fmt(x, unit="", nd=2):
    if x is None:
        return "—"
    return f"{x:,.{nd}f}{unit}" if isinstance(x, float) else f"{x:,}{unit}"


def gen_status(world: dict) -> str:
    L = ["# Tape-out targets: status", "",
         f"<!-- {GENERATED.format(src='targets/*.toml and targets/results/*.json')} -->", "",
         "One RTL core, one row per target. A number is only shown with the run",
         "that produced it; an empty cell means that step has not been run for",
         "this target. Pre-layout numbers have no wires and an ideal clock:",
         "they bound what place and route can reach, they do not predict it.", "",
         "| Target | Kind | PDK | Top | Clock | Die (µm) | Cell area (µm², pre-layout) | Pre-layout setup slack, slowest corner | Signoff (LibreLane) |",
         "|---|---|---|---|---|---|---|---|---|"]
    for name, t in world["targets"].items():
        r = world["results"].get(name, {})
        top = t.get("design", {}).get("top") or t.get("carrier", {}).get("core", "")
        if t["kind"] == "tinytapeout":
            die = f"{t['tiles']} tiles"
            clock = f"{t['design']['clock_period_ns']} ns"
        else:
            die = "{:g} × {:g}".format(*t["floorplan"]["die_um"])
            clock = f"{t['design']['clock_period_ns']} ns"
        area = r.get("synth", {}).get("area_um2")
        worst = None
        corner = None
        for cn, cv in r.get("sta", {}).get("corners", {}).items():
            if worst is None or cv["setup_ws_ns"] < worst:
                worst, corner = cv["setup_ws_ns"], cn
        sl = f"{worst:+.2f} ns ({corner})" if worst is not None else "—"
        sta_p = r.get("sta", {}).get("period_ns")
        if worst is not None and sta_p is not None and float(sta_p) != float(t["design"]["clock_period_ns"]):
            sl += f", measured at {sta_p:g} ns"   # never shown against a clock it was not measured at
        so = world["results"].get(f"{name}.signoff", {}).get("verdict", "not run")
        if t["kind"] == "tinytapeout":
            so = "Tiny Tapeout gds workflow (.github/workflows/gds.yaml)"
        L.append(f"| `{name}` | {t['kind']} | {t['pdk']} | `{top}` | {clock} | {die} | {fmt(area, nd=0) if area else '—'} | {sl} | {so} |")
    L += ["", "## Where each number comes from", ""]
    any_r = False
    for name, r in world["results"].items():
        if name.endswith(".signoff"):
            continue
        any_r = True
        s, st = r.get("synth", {}), r.get("sta", {})
        L.append(f"### `{name}`")
        L.append("")
        if s:
            L.append(f"- Synthesis, **measured** ({s['tool']}, {s['pdk_label']}, `{s['command']}`): "
                     f"{s['area_um2']:,.0f} µm² in {s['cells']:,} cells, {s['flops']:,} flip-flops; "
                     f"{s['util_pct']:.1f}% of the die.")
        if st:
            L.append(f"- Static timing, **measured pre-layout** ({st['tool']}, `{st['command']}`), "
                     f"clock {st['period_ns']} ns, inputs/outputs {st['io_delay_pct']}% of the period:")
            L.append("")
            L.append("  | Corner | Setup slack | Hold slack | Worst register-to-register path | Its clock limit, pre-layout (not a rating) |")
            L.append("  |---|---|---|---|---|")
            for cn, cv in st["corners"].items():
                L.append(f"  | {cn} | {cv['setup_ws_ns']:+.2f} ns | {cv['hold_ws_ns']:+.2f} ns | "
                         f"{cv['reg2reg_ns']:.2f} ns | {1000.0 / cv['reg2reg_ns']:.1f} MHz |")
        L.append("")
    if not any_r:
        L.append("No target has been synthesised yet.")
        L.append("")
    return "\n".join(L).rstrip() + "\n"


# --------------------------------------------------------------------------
# check
# --------------------------------------------------------------------------

REQUIRED = {
    "tinytapeout": ["name", "kind", "summary", "pdk", "tiles", "design"],
    "macro": ["name", "kind", "summary", "pdk", "design", "floorplan", "signoff"],
    "carrier": ["name", "kind", "summary", "pdk", "design", "floorplan", "carrier", "signoff"],
}


def check(world: dict, verbose=False) -> list[str]:
    errs: list[str] = []

    def e(rule, msg):
        errs.append(f"{rule}  {msg}")

    pdks, frames = world["pdks"], world["frames"]
    ll = set(world["ll_vars"]["current"])
    dep = set(world["ll_vars"]["deprecated"])

    # T1
    for name, t in world["targets"].items():
        k = t.get("kind")
        if k not in REQUIRED:
            e("T1", f"{name}: unknown kind {k!r}")
            continue
        for key in REQUIRED[k]:
            if key not in t:
                e("T1", f"{name}: missing {key!r}")
        if t.get("name") != name:
            e("T1", f"{name}: name = {t.get('name')!r} must equal the file name")
        if t.get("pdk") not in pdks:
            e("T1", f"{name}: unknown pdk {t.get('pdk')!r}")
        if k in ("macro", "carrier"):
            for key in ("clock_period_ns",):
                if key not in t.get("design", {}):
                    e("T1", f"{name}: design.{key} missing")
            if k == "macro" and "top" not in t.get("design", {}):
                e("T1", f"{name}: design.top missing")
    if errs:
        return errs

    # T2
    core = core_sources(world)
    if not core:
        e("T2", "info.yaml lists no core sources")
    for name, t in world["targets"].items():
        if t["kind"] == "tinytapeout":
            continue
        srcs = target_sources(world, t)
        if srcs[:len(core)] != core:
            e("T2", f"{name}: does not build the shared core first ({srcs[:3]} ...)")
        for f in srcs:
            if read_file(world, f) is None and f not in generated_names(world):
                e("T2", f"{name}: source {f} does not exist")

    # T3
    tt = tt_target(world)
    info, cfg = world["info"], world["tt_config"]
    if tt["design"].get("top") != info.get("top_module"):
        e("T3", f"{tt['name']}: top {tt['design'].get('top')!r} != info.yaml {info.get('top_module')!r}")
    if tt.get("tiles") != info.get("tiles"):
        e("T3", f"{tt['name']}: tiles {tt.get('tiles')!r} != info.yaml {info.get('tiles')!r}")
    if float(tt["design"].get("clock_period_ns", -1)) != float(cfg.get("CLOCK_PERIOD", -2)):
        e("T3", f"{tt['name']}: clock {tt['design'].get('clock_period_ns')} ns != src/config.json {cfg.get('CLOCK_PERIOD')}")
    hz = info.get("clock_hz")
    if hz and abs(1e9 / float(hz) - float(tt["design"].get("clock_period_ns", 0))) > 1e-6:
        e("T3", f"{tt['name']}: clock {tt['design'].get('clock_period_ns')} ns != info.yaml clock_hz {hz}")

    # T4
    for name, t in world["targets"].items():
        if t["kind"] != "carrier":
            continue
        c = t["carrier"]
        if c.get("frame") not in frames:
            e("T4", f"{name}: unknown frame {c.get('frame')!r}")
            continue
        fr = frames[c["frame"]]
        if t["pdk"] != fr["pdk"]:
            e("T4", f"{name}: pdk {t['pdk']} but frame {c['frame']} is {fr['pdk']}")
        n = pad_count(world, c["frame"])
        seen = {}
        cpad = clock_pad(t)
        if cpad is not None:
            seen[cpad] = "clock"
        elif c["clock"] not in fr["core_inputs"]:
            e("T4", f"{name}: clock {c['clock']!r} is neither 'pad N' nor a frame input {fr['core_inputs']}")
        for term in c.get("reset_n", []):
            if term.lstrip("!") not in fr["core_inputs"]:
                e("T4", f"{name}: reset term {term!r} is not a frame input")
        macro_files = core_sources(world) + t["design"].get("files", [])
        try:
            mports = module_ports(world, macro_files, c["macro"])
        except RuntimeError as ex:
            e("T4", f"{name}: {ex}")
            continue
        driven = {}
        for p in c["pins"]:
            pad = p.get("pad")
            if not isinstance(pad, int) or not 0 <= pad < n:
                e("T4", f"{name}: pad {pad!r} outside 0..{n-1}")
                continue
            if pad in fr["reserved_pads"]:
                e("T4", f"{name}: pad {pad} is reserved by the frame")
            if pad in seen:
                e("T4", f"{name}: pad {pad} used twice ({seen[pad]} and {p})")
            seen[pad] = p
            for kind in ("in", "out", "oe"):
                if kind not in p:
                    continue
                try:
                    base, idx = bit(p[kind])
                except ValueError as ex:
                    e("T4", f"{name}: {ex}")
                    continue
                if base not in mports:
                    e("T4", f"{name}: pad {pad}: {base} is not a port of {c['macro']}")
                    continue
                d, w = mports[base]
                want = "input" if kind == "in" else "output"
                if d != want:
                    e("T4", f"{name}: pad {pad}: {p[kind]} is an {d}, used as {kind}")
                if (idx is None and w != 1) or (idx is not None and idx >= w):
                    e("T4", f"{name}: pad {pad}: {p[kind]} is not a bit of {base}[{w-1}:0]")
                key = (base, idx if idx is not None else 0)
                if kind == "in":
                    if key in driven:
                        e("T4", f"{name}: {p[kind]} driven from two pads")
                    driven[key] = pad
                else:
                    driven.setdefault(("out", key), pad)
        for base, (d, w) in mports.items():
            if base in ("clk", "rst_n") or base in (fr["power"]["vdd"], fr["power"]["gnd"]):
                continue
            for i in range(w):
                if d == "input" and (base, i) not in driven:
                    e("T4", f"{name}: macro input {base}[{i}] has no pad")
                if d == "output" and ("out", (base, i)) not in driven:
                    e("T4", f"{name}: macro output {base}[{i}] reaches no pad")
        if cpad is not None and any(q.get("pad") == cpad for q in c["pins"]):
            e("T4", f"{name}: clock pad {cpad} is also in the pin list")
        if "clk" not in mports or "rst_n" not in mports:
            e("T4", f"{name}: {c['macro']} needs clk and rst_n ports")

    # T5
    if not errs:
        try:
            gen = generated_files(world)
        except (Exception, SystemExit) as ex:  # a broken target can break generation
            e("T5", f"generation failed: {ex}")
            gen = {}
        for rel, text in gen.items():
            have = read_file(world, rel)
            if have != text:
                e("T5", f"{rel} is stale: run `python3 syn/targets/tapeout.py generate`")

    # T6
    for name, t in world["targets"].items():
        if t["kind"] == "tinytapeout":
            continue
        try:
            cfgs = gen_configs(world, t)
        except SystemExit:
            continue                  # T5 and T12 report why
        for rel, text in cfgs.items():
            if not rel.endswith(".json"):
                continue
            for key in json.loads(text):
                if key in ("//", "meta"):
                    continue
                if key in dep:
                    e("T6", f"{rel}: {key} is a deprecated name in LibreLane {LIBRELANE_VERSION}")
                elif key not in ll:
                    e("T6", f"{rel}: {key} is not a LibreLane {LIBRELANE_VERSION} variable")

    # T7
    for name, t in world["targets"].items():
        if t["kind"] != "carrier" or errs:
            continue
        c = t["carrier"]
        fr = frames[c["frame"]]
        rel = wrapper_rtl_path(world, t)
        files = target_sources(world, t) + [rel]
        try:
            got = module_ports(world, files, fr["module"], defines=("USE_POWER_PINS",))
        except RuntimeError as ex:
            e("T7", f"{name}: {ex}")
            continue
        want = {p["name"]: (p["dir"], p["msb"] - p["lsb"] + 1)
                for p in world["frame_ports"][c["frame"]]["ports"]}
        if got != want:
            missing = sorted(set(want) - set(got))
            extra = sorted(set(got) - set(want))
            diff = sorted(k for k in set(got) & set(want) if got[k] != want[k])
            e("T7", f"{name}: {fr['module']} ports differ from {fr['repo']}@{fr['commit'][:7]}: "
                    f"missing {missing}, extra {extra}, changed {diff}")

    # T8
    for name, t in world["targets"].items():
        r = world["results"].get(name, {}).get("synth")
        if not r or t["kind"] == "tinytapeout":
            continue
        w, h = t["floorplan"]["die_um"]
        util = 100.0 * r["area_um2"] / (w * h)
        cap = t["floorplan"]["max_util_pct"]
        if util > cap:
            e("T8", f"{name}: cells {r['area_um2']:,.0f} um2 = {util:.1f}% of the {w:g} x {h:g} die, over the {cap}% cap")

    # T9
    for name, t in world["targets"].items():
        for k in t.get("inherit_tt", []):
            if k == TT_STEPS_KEY:
                if not world["tt_config"].get("meta", {}).get("substituting_steps"):
                    e("T9", f"{name}: inherit_tt {k} is not set in src/config.json")
                if t.get("substituting_steps"):
                    e("T9", f"{name}: {k} is both inherited and set in [substituting_steps]")
                continue
            if k not in world["tt_config"]:
                e("T9", f"{name}: inherit_tt {k} is not set in src/config.json")
            elif k not in ll:
                e("T9", f"{name}: inherit_tt {k} is not a LibreLane {LIBRELANE_VERSION} variable")
            if k in t.get("librelane", {}):
                e("T9", f"{name}: {k} is both inherited and set in [librelane]")

    # T10
    for name, t in world["targets"].items():
        if t["kind"] == "tinytapeout":
            continue
        for k, v in target_steps(world, t).items():
            base = k[1:] if k[:1] in "+-" else k
            if base not in CLASSIC_STEPS:
                e("T10", f"{name}: substituting_steps names {base!r}, not a step of LibreLane {LIBRELANE_VERSION}'s Classic flow")
            if not isinstance(v, str) or v not in CLASSIC_STEPS:
                e("T10", f"{name}: substituting_steps[{k!r}] = {v!r} is not a step of the Classic flow")

    # T11
    for name, t in world["targets"].items():
        lim = t.get("pnr_limits")
        sdc_by_hand = [k for k in ("PNR_SDC_FILE", "SIGNOFF_SDC_FILE") if k in t.get("librelane", {})]
        if sdc_by_hand:
            e("T11", f"{name}: {', '.join(sdc_by_hand)} set by hand; use [pnr_limits] (signoff keeps LibreLane's SDC)")
        if not lim:
            continue
        if t["kind"] != "macro":
            e("T11", f"{name}: [pnr_limits] is supported for macros only")
        pdk_lim = world["pdks"].get(t["pdk"], {}).get("limits", {})
        for k, v in lim.items():
            if k not in PNR_LIMIT_KEYS:
                e("T11", f"{name}: pnr_limits.{k} is not one of {', '.join(PNR_LIMIT_KEYS)}")
                continue
            cap = pdk_lim.get(PNR_LIMIT_KEYS[k][0])
            if not isinstance(v, (int, float)) or v <= 0 or cap is None or v > cap:
                e("T11", f"{name}: pnr_limits.{k} = {v!r} must be > 0 and at most the PDK's {cap!r} (tighter only)")

    # T12
    for name, t in world["targets"].items():
        if t["kind"] != "carrier" or "pins" not in world["frame_ports"].get(t["carrier"]["frame"], {}):
            continue
        c = t["carrier"]
        fw, fh = frames[c["frame"]]["die_um"]
        w, h = t["floorplan"]["die_um"]
        lx, ly = c["location_um"]
        gap = {"W": lx, "S": ly, "E": fw - lx - w, "N": fh - ly - h}
        if min(gap.values()) < 0:
            e("T12", f"{name}: core {w:g} x {h:g} at ({lx:g}, {ly:g}) leaves the {fw:g} x {fh:g} frame die")
            continue
        boxes = row_obstructions(t) + ([t["floorplan"]["logic_box_um"]] if "logic_box_um" in t["floorplan"] else [])
        for r in boxes:
            if not (0 <= r[0] < r[2] <= w and 0 <= r[1] < r[3] <= h):
                e("T12", f"{name}: row obstruction or logic box {r} is not inside the {w:g} x {h:g} core")
        try:
            core_pin_plan(world, t)
        except SystemExit as ex:
            e("T12", f"{name}: {ex}")
            continue
        text = read_file(world, f"targets/{t['_stem']}/pin_order.cfg")
        if text is None:
            e("T12", f"{name}: targets/{t['_stem']}/pin_order.cfg is missing")
            continue
        placed = pin_order_positions(world, t, text)
        ports = module_ports(world, [core_rtl_path(t)], c["core"])
        bits = {f"{p}[{i}]" if wd > 1 else p for p, (d, wd) in ports.items() for i in range(wd)}
        planned = set(placed)
        if planned != bits:
            e("T12", f"{name}: pin order and {c['core']} ports differ: "
                     f"not placed {sorted(bits - planned)[:4]}, not a port {sorted(planned - bits)[:4]}")
        fpins = world["frame_ports"][c["frame"]]["pins"]
        for pin, (side, pos) in placed.items():
            lo, hi = (ly, ly + h) if side in "WE" else (lx, lx + w)
            want = min(max(fpins[pin][1], lo), hi)
            if fpins[pin][0] != side or abs(pos - want) > gap[side]:
                e("T12", f"{name}: core pin {pin} at {side} {pos:.2f} is not opposite frame pin "
                         f"{fpins[pin][0]} {fpins[pin][1]:.2f} (gap {gap[side]:g} um)")

    # T13
    mk = read_file(world, "test/Makefile") or ""
    mprog = re.search(r"^prog:[^\n]*\n((?:\t[^\n]*\n)+)", mk, re.M)
    built = set(re.findall(r"\b([\w.-]+\.hex)\b", mprog.group(1))) if mprog else set()
    if mprog and re.search(r"mkmodes\.py", mprog.group(1)):
        built.add("modes.hex")        # mkmodes.py writes test/modes.hex itself
    for name, t in world["targets"].items():
        ls = t.get("lockstep")
        feats = t.get("design", {}).get("defines", [])
        if ls is None:
            if feats:
                e("T13", f"{name}: design.defines {feats} but no [lockstep] table: the reference would lack them")
            continue
        for k in ls:
            if k not in LOCKSTEP_KEYS:
                e("T13", f"{name}: lockstep.{k} is not one of {', '.join(LOCKSTEP_KEYS)}")
        for d in feats:
            if d not in ls.get("defines", []):
                e("T13", f"{name}: design define {d} is not in lockstep.defines: the reference RTL would be built without it")
        for f in ls.get("rtl", []):
            if read_file(world, f) is None:
                e("T13", f"{name}: lockstep.rtl {f} does not exist")
        for prg in ls.get("programs", []):
            if prg not in built:
                e("T13", f"{name}: lockstep program {prg} is not built by test/Makefile prog")
        for m in ls.get("netlist_mutants", []):
            if not re.fullmatch(r"net-stuck:[A-Za-z_][\w.$]*\[\d+\]", m):
                e("T13", f"{name}: netlist mutant {m!r} is not net-stuck:NET[i]")
    return errs


# A target's [lockstep] table (rule T13): how its lockstep bench and G7 differ
# from the default (the plain bench, the three programs).
LOCKSTEP_KEYS = ("defines", "rtl", "programs", "netlist_mutants", "harden_mutants")


def generated_names(world: dict) -> set[str]:
    names = set()
    for t in world["targets"].values():
        if t.get("kind") == "carrier":
            names.add(core_rtl_path(t))
            names.add(wrapper_rtl_path(world, t))
    return names


# --------------------------------------------------------------------------
# signoff gates
# --------------------------------------------------------------------------

def gates(world: dict, t: dict, metrics: dict, stage: str = "core") -> list[tuple[str, str, bool, str]]:
    """[(gate, what, passed, detail)] for one finished LibreLane run.

    A metric that is missing fails its gate: an unreported number is not a
    passing one."""
    s = t["signoff"]
    pdk = world["pdks"][t["pdk"]]
    rows = []

    def need(key):
        return metrics.get(key)

    def row(g, what, ok, detail):
        rows.append((g, what, bool(ok), detail))

    # G1 setup / G2 hold, every corner
    for kind, g, floor in (("setup", "G1", s.get("setup_min_ns", 0.0)),
                           ("hold", "G2", s.get("hold_min_ns", 0.0))):
        for cn in pdk["corners"]:
            v = need(f"timing__{kind}__ws__corner:{cn}")
            r2r = need(f"timing__{kind}_r2r__ws__corner:{cn}")
            note = "" if r2r is None else f", flop to flop {r2r:+.3f}"   # shows whether a pin path is the worst
            row(g, f"{kind} slack {cn}", v is not None and v >= floor,
                "missing" if v is None else f"{v:+.3f} ns (floor {floor:+.2f}{note})")
    # G3 physical verification
    for key, what in (("route__drc_errors", "router DRC"),
                      ("magic__drc_error__count", "Magic DRC"),
                      ("klayout__drc_error__count", "KLayout DRC"),
                      ("magic__illegal_overlap__count", "illegal overlaps"),
                      ("design__lvs_error__count", "LVS errors"),
                      ("antenna__violating__nets", "antenna nets")):
        v = need(key)
        row("G3", what, v == 0, "missing" if v is None else str(v))
    # G4 electrical limits, every corner
    for key, what, allow in (("design__max_slew_violation__count", "max slew", s.get("max_slew", 0)),
                             ("design__max_cap_violation__count", "max capacitance", s.get("max_cap", 0)),
                             ("design__max_fanout_violation__count", "max fanout", s.get("max_fanout", 0))):
        for cn in pdk["corners"]:
            v = need(f"{key}__corner:{cn}")
            row("G4", f"{what} {cn}", v is not None and v <= allow,
                "missing" if v is None else f"{v} (allowed {allow})")
    # G5 netlist integrity
    for key, what in (("design__instance_unmapped__count", "unmapped cells"),
                      ("synthesis__check_error__count", "synthesis check errors"),
                      ("design__power_grid_violation__count", "power grid violations")):
        v = need(key)
        if stage == "wrapper" and key != "design__power_grid_violation__count":
            continue
        row("G5", what, v == 0, "missing" if v is None else str(v))
    # G6 utilisation
    if stage == "core":
        v = need("design__instance__utilization")
        cap = s.get("max_util_pct", 70) / 100.0
        row("G6", "placed utilisation", v is not None and v <= cap,
            "missing" if v is None else f"{100*v:.1f}% (cap {100*cap:.0f}%)")
    return rows


def passing_metrics(world: dict, t: dict) -> dict:
    """A metrics.json that passes every gate: the mutants' starting point."""
    m = {}
    for cn in world["pdks"][t["pdk"]]["corners"]:
        m[f"timing__setup__ws__corner:{cn}"] = 1.0
        m[f"timing__hold__ws__corner:{cn}"] = 0.2
        for k in ("slew", "cap", "fanout"):
            m[f"design__max_{k}_violation__count__corner:{cn}"] = 0
    for k in ("route__drc_errors", "magic__drc_error__count", "klayout__drc_error__count",
              "magic__illegal_overlap__count", "design__lvs_error__count", "antenna__violating__nets",
              "design__instance_unmapped__count", "synthesis__check_error__count",
              "design__power_grid_violation__count"):
        m[k] = 0
    m["design__instance__utilization"] = 0.40
    return m


# --------------------------------------------------------------------------
# mutants
# --------------------------------------------------------------------------

def mutants(world: dict) -> int:
    base_errs = check(world)
    if base_errs:
        print("check fails before mutation; fix that first:")
        for x in base_errs:
            print("  " + x)
        return 1
    cases = []
    tts = tt_target(world)
    macros = [t for t in world["targets"].values() if t["kind"] == "macro"]
    carriers = [t for t in world["targets"].values() if t["kind"] == "carrier"]

    def mut(name, rule, fn):
        cases.append((name, rule, fn))

    def edit_target(stem, f):
        def go(w):
            f(w["targets"][stem])
        return go

    m0 = macros[0]["_stem"]
    mut("T1 missing floorplan", "T1", edit_target(m0, lambda t: t.pop("floorplan")))
    mut("T1 unknown pdk", "T1", edit_target(m0, lambda t: t.__setitem__("pdk", "sky90")))
    mut("T1 name mismatch", "T1", edit_target(m0, lambda t: t.__setitem__("name", "other")))
    mut("T2 macro drops a core file", "T2",
        lambda w: w["info"]["source_files"].append("core/does_not_exist.sv"))
    mut("T3 tiles drift", "T3", edit_target(tts["_stem"], lambda t: t.__setitem__("tiles", "8x2")))
    mut("T3 clock drift", "T3", lambda w: w["tt_config"].__setitem__("CLOCK_PERIOD", 25))
    mut("T3 top drift", "T3", lambda w: w["info"].__setitem__("top_module", "tt_um_other"))
    if carriers:
        c0 = carriers[0]["_stem"]

        def first_pin(t):
            return t["carrier"]["pins"][0]
        mut("T4 pad out of range", "T4", edit_target(c0, lambda t: first_pin(t).__setitem__("pad", 99)))
        fr0 = world["frames"][carriers[0]["carrier"]["frame"]]
        if fr0["reserved_pads"]:
            mut("T4 reserved pad", "T4", edit_target(c0, lambda t: first_pin(t).__setitem__("pad", fr0["reserved_pads"][0])))
        mut("T4 pad used twice", "T4", edit_target(c0, lambda t: t["carrier"]["pins"][1].__setitem__("pad", first_pin(t)["pad"])))
        mut("T4 macro input unconnected", "T4", edit_target(c0, lambda t: t["carrier"]["pins"].pop(0)))
        mut("T4 output used as input", "T4", edit_target(c0, lambda t: first_pin(t).__setitem__("in", t["carrier"]["pins"][-1].get("out", "nope"))))
        mut("T4 unknown macro port", "T4", edit_target(c0, lambda t: first_pin(t).__setitem__("in", "no_such_port[0]")))
        mut("T4 bit out of range", "T4", edit_target(c0, lambda t: first_pin(t).__setitem__("in", re.sub(r"\[\d+\]", "[63]", first_pin(t)["in"]))))
        mut("T4 reset from unknown signal", "T4", edit_target(c0, lambda t: t["carrier"].__setitem__("reset_n", ["!nobody"])))
        cof = [t for t in carriers if clock_pad(t) is not None]
        if cof:
            cc = cof[0]["_stem"]
            mut("T4 clock pad also a pin", "T4", edit_target(cc, lambda t: t["carrier"]["pins"].append({"pad": clock_pad(t), "in": "gpio_in[0]"})))
        rel = core_rtl_path(carriers[0])
        txt = read_file(world, rel)
        mut("T5 hand-edited carrier RTL", "T5", lambda w: w["files"].__setitem__(rel, txt.replace("1'b1;", "1'b0;", 1)))
        relw = wrapper_rtl_path(world, carriers[0])
        txtw = read_file(world, relw)
        # T7: drop one frame port from the wrapper text the check elaborates,
        # with T5 silenced by also editing the generator's view of the frame.
        def t7(w, relw=relw, txtw=txtw, frame=carriers[0]["carrier"]["frame"]):
            ports = w["frame_ports"][frame]["ports"]
            victim = next(p for p in ports if p["dir"] == "input" and not p.get("power")
                          and p["name"] not in w["frames"][frame]["core_inputs"]
                          and p["name"] != w["frames"][frame]["pad_in"])
            w["files"][relw] = re.sub(rf"^\s*input\s+wire\s+(\[[^\]]*\]\s+)?{victim['name']},?\n", "", txtw, flags=re.M)
            w["_skip_t5"] = True
        mut("T7 wrapper loses a frame port", "T7", t7)
    mut("T5 stale LibreLane config", "T5", edit_target(m0, lambda t: t["design"].__setitem__("clock_period_ns", 13.0)))
    mut("T6 unknown LibreLane variable", "T6", edit_target(m0, lambda t: t.setdefault("librelane", {}).__setitem__("NOT_A_VARIABLE", 1)))
    mut("T6 deprecated LibreLane variable", "T6", edit_target(m0, lambda t: t.setdefault("librelane", {}).__setitem__("FP_PDN_MULTILAYER", 0)))
    inh = [t for t in macros + carriers if t.get("inherit_tt")]
    if inh:
        i0 = inh[0]["_stem"]
        k0 = inh[0]["inherit_tt"][0]
        mut("T9 inherited key missing from src/config.json", "T9", lambda w: w["tt_config"].pop(k0))
        mut("T9 inherited key also set locally", "T9", edit_target(i0, lambda t: t.setdefault("librelane", {}).__setitem__(k0, 1)))
        mut("T9 inherited key not a LibreLane name", "T9", edit_target(i0, lambda t: t["inherit_tt"].append("TP_NOT_A_VARIABLE")))
    mut("T10 an unknown flow step", "T10", edit_target(m0, lambda t: (t.get("inherit_tt", []).remove(TT_STEPS_KEY) if TT_STEPS_KEY in t.get("inherit_tt", []) else None,
                                                                      t.__setitem__("substituting_steps", {"+OpenROAD.ResizerTimingPostGRT": "OpenROAD.RepairDesignPostGRTX"}))))
    mut("T10 a step relative to an unknown step", "T10", edit_target(m0, lambda t: (t.get("inherit_tt", []).remove(TT_STEPS_KEY) if TT_STEPS_KEY in t.get("inherit_tt", []) else None,
                                                                                t.__setitem__("substituting_steps", {"+OpenROAD.ResizerTimingPostGRTX": "OpenROAD.RepairDesignPostGRT"}))))
    lim = [t for t in macros if t.get("pnr_limits")]
    if lim:
        l0 = lim[0]["_stem"]
        mut("T11 a place-and-route limit looser than the PDK's", "T11", edit_target(l0, lambda t: t["pnr_limits"].__setitem__(
            "max_transition_ns", 10.0 * float(world["pdks"][t["pdk"]]["limits"]["max_transition_ns"]))))
        mut("T11 an unknown place-and-route limit", "T11", edit_target(l0, lambda t: t["pnr_limits"].__setitem__("max_fanout", 4)))
    mut("T11 a hand-set signoff SDC", "T11", edit_target(m0, lambda t: t.setdefault("librelane", {}).__setitem__("SIGNOFF_SDC_FILE", "dir::my.sdc")))
    stp = [t for t in macros + carriers if TT_STEPS_KEY in t.get("inherit_tt", [])]
    if stp:
        mut("T9 inherited flow steps also set locally", "T9", edit_target(stp[0]["_stem"], lambda t: t.__setitem__("substituting_steps", {"+OpenROAD.CTS": "OpenROAD.RepairDesignPostGRT"})))
        mut("T9 inherited flow steps missing from src/config.json", "T9", lambda w: w["tt_config"].pop("meta"))
    pc = [t for t in carriers if "pins" in world["frame_ports"].get(t["carrier"]["frame"], {})]
    if pc:
        p0 = pc[0]["_stem"]
        mut("T12 core leaves the frame die", "T12", edit_target(p0, lambda t: t["carrier"].__setitem__("location_um", [t["carrier"]["location_um"][0] + 100, t["carrier"]["location_um"][1]])))
        mut("T12 logic box outside the core", "T12", edit_target(p0, lambda t: t["floorplan"].__setitem__("logic_box_um", [-10, 0, 100, 100])))
        mut("T12 pins too sparse to face their frame pins", "T12", edit_target(p0, lambda t: t["floorplan"].__setitem__("pin_pitch_um", 60)))
        relp = f"targets/{p0}/pin_order.cfg"
        txtp = read_file(world, relp)

        def t10_swap(w, relp=relp, txtp=txtp):
            # two pins of one side trade places in the file LibreLane reads
            lines = txtp.split("\n")
            i = next(k for k in range(len(lines) - 3) if lines[k][:1] not in "#$" and lines[k + 1].startswith("$")
                     and lines[k + 2][:1] not in "#$")
            lines[i], lines[i + 2] = lines[i + 2], lines[i]
            w["files"][relp] = "\n".join(lines)
            w["_skip_t5"] = True
        mut("T12 pin order file puts a pin away from its frame pin", "T12", t10_swap)

        def t10_drop(w, relp=relp, txtp=txtp):
            lines = txtp.split("\n")
            i = next(k for k in range(len(lines)) if lines[k][:1] not in "#$")
            w["files"][relp] = "\n".join(lines[:i] + ["$1"] + lines[i + 1:])
            w["_skip_t5"] = True
        mut("T12 pin order file misses a core pin", "T12", t10_drop)
    lsk = [t for t in macros + carriers if t.get("lockstep")]
    if lsk:
        k0s = lsk[0]["_stem"]
        mut("T13 unknown lockstep key", "T13", edit_target(k0s, lambda t: t["lockstep"].__setitem__("programz", [])))
        mut("T13 lockstep program nobody builds", "T13", edit_target(k0s, lambda t: t["lockstep"].setdefault("programs", []).append("nobody.hex")))
        mut("T13 lockstep RTL file missing", "T13", edit_target(k0s, lambda t: t["lockstep"].setdefault("rtl", []).append("src/accel/no_such_unit.sv")))
        mut("T13 malformed netlist mutant", "T13", edit_target(k0s, lambda t: t["lockstep"].setdefault("netlist_mutants", []).append("net-stuck:whole_bus")))
    fdk = [t for t in macros + carriers if t.get("design", {}).get("defines")]
    if fdk:
        f0 = fdk[0]["_stem"]
        d0 = fdk[0]["design"]["defines"][0]
        mut("T13 feature define missing from the bench (reference without the feature)", "T13",
            edit_target(f0, lambda t: t["lockstep"].__setitem__("defines", [d for d in t["lockstep"].get("defines", []) if d != d0])))
        mut("T13 feature build with no lockstep table", "T13", edit_target(f0, lambda t: t.pop("lockstep")))
    mut("T8 cells overflow the die", "T8", lambda w: w["results"].__setitem__(m0, {"synth": {"area_um2": 10.0 * w["targets"][m0]["floorplan"]["die_um"][0] * w["targets"][m0]["floorplan"]["die_um"][1]}}))

    killed = 0
    for name, rule, fn in cases:
        w = copy.deepcopy(world)
        fn(w)
        errs = check_for_mutant(w, rule)
        ok = any(x.startswith(rule + " ") for x in errs)
        killed += ok
        print(f"  {'killed' if ok else 'SURVIVED'}  {name}" + ("" if ok else f"  (errors: {errs[:2]})"))

    # signoff gate mutants, on every hardenable target
    gate_cases = 0
    for t in macros + carriers:
        good = passing_metrics(world, t)
        rows = gates(world, t, good)
        if not all(r[2] for r in rows):
            print(f"  SURVIVED  {t['name']}: the all-pass metrics fail a gate")
            continue
        for key in sorted(good):
            for how in ("remove", "break"):
                m = dict(good)
                if how == "remove":
                    del m[key]
                elif "timing__" in key:
                    m[key] = -0.5
                elif "utilization" in key:
                    m[key] = 0.99
                else:
                    m[key] = 3
                gate_cases += 1
                if all(r[2] for r in gates(world, t, m)):
                    print(f"  SURVIVED  {t['name']}: gates pass with {key} {how}d")
                else:
                    killed += 1
    total = len(cases) + gate_cases
    print(f"mutants: {killed}/{total} killed ({len(cases)} check rules, {gate_cases} signoff-gate metrics)")
    return 0 if killed == total else 1


def rtl_mutants(world: dict) -> int:
    """Break target RTL one line at a time; the lockstep bench must fail."""
    spec_p = TARGETS / "_mutants.toml"
    if not spec_p.exists():
        print("no targets/_mutants.toml")
        return 1
    spec = load_toml(spec_p)
    bench = spec["bench"]
    cases = []
    for m in spec.get("mutant", []):
        cases.append((f"{m['file']}: {m['why']}", m["file"], m["find"], m["replace"], m.get("bench", bench)))
    for t in world["targets"].values():
        if t.get("kind") != "carrier":
            continue
        outs = [p for p in t["carrier"]["pins"] if pin_role(p) == "out" and "oe" not in p]
        if len(outs) < 2:
            continue
        w = copy.deepcopy(world)
        tt = w["targets"][t["_stem"]]
        a, b = [p for p in tt["carrier"]["pins"] if pin_role(p) == "out" and "oe" not in p][:2]
        a["out"], b["out"] = b["out"], a["out"]
        rel = core_rtl_path(t)
        cases.append((f"{rel}: pads {a['pad']} and {b['pad']} swapped in the pin map",
                      rel, None, gen_core_rtl(w, tt), bench))

    def run_bench(cmd):
        r = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)
        return r.returncode, r.stdout + r.stderr

    for cmd in sorted({tuple(c[4]) for c in cases} | {tuple(bench)}):
        rc, out = run_bench(list(cmd))
        if rc:
            print(f"the bench {' '.join(cmd)} fails before mutation:\n" + out[-2000:])
            return 1
    killed = 0
    for why, rel, find, repl, cmd in cases:
        p = ROOT / rel
        orig = p.read_text()
        if find is None:
            new = repl
        else:
            if orig.count(find) != 1:
                print(f"  BROKEN    {why}: text to replace found {orig.count(find)} times")
                continue
            new = orig.replace(find, repl)
        try:
            p.write_text(new)
            rc, out = run_bench(cmd)
        finally:
            p.write_text(orig)
        ok = rc != 0
        killed += ok
        print(f"  {'killed' if ok else 'SURVIVED'}  {why}")
    print(f"rtl mutants: {killed}/{len(cases)} killed")
    return 0 if killed == len(cases) else 1


def check_for_mutant(w: dict, rule: str) -> list[str]:
    _PORT_CACHE.clear()
    if w.pop("_skip_t5", False):
        # T7's mutant edits the wrapper text; let T5 not mask it.
        orig = generated_files
        try:
            globals()["generated_files"] = lambda world: {}
            return check(w)
        finally:
            globals()["generated_files"] = orig
    return check(w)


# --------------------------------------------------------------------------
# synthesis and static timing
# --------------------------------------------------------------------------

def liberty(pdk_root: Path, pdk_name: str, pdk: dict, pvt: str) -> Path:
    scl = pdk["scl"]
    name = pdk.get("lib_file", "{scl}__{pvt}.lib").format(scl=scl, pvt=pvt)
    return pdk_root / pdk_name / "libs.ref" / scl / "lib" / name


def synth_top(world: dict, t: dict) -> tuple[str, list[str]]:
    if t["kind"] == "carrier":
        return t["carrier"]["core"], target_sources(world, t)
    return t["design"]["top"], target_sources(world, t)


def build_dir(t: dict) -> Path:
    d = ROOT / "targets" / ".build" / t["_stem"]
    d.mkdir(parents=True, exist_ok=True)
    return d


def run_synth(world: dict, t: dict, pdk_root: Path, label: str) -> dict:
    pdk = world["pdks"][t["pdk"]]
    lib = liberty(pdk_root, t["pdk"], pdk, pdk["lib_pvt"]["tt"])
    if not lib.exists():
        raise SystemExit(f"no liberty at {lib}")
    top, files = synth_top(world, t)
    bd = build_dir(t)
    period_ps = int(t["design"]["clock_period_ns"] * 1000)
    rel = lambda p: os.path.relpath(p, ROOT)
    # Cells the target's LibreLane run may not use are marked dont_use, so
    # the area is the one place and route starts from.
    lib_used = lib
    excl = merged_librelane(world, t).get("SYNTH_EXCLUDED_CELL_FILE")
    if excl:
        excl_path = (ROOT / "targets" / t["_stem"] / excl.replace("dir::", "")).resolve()
        lib_used = bd / "lib_dont_use.lib"
        mark_dont_use(lib, excl_path, lib_used)
    # The defines LibreLane will synthesise with (e.g. TP_SKY130_DRIVE turns
    # tp_drive into real sky130 buffers), and the liberty cells read as
    # black boxes so a hand-instantiated cell is kept, not lost.
    defs = "".join(f" -D{d}" for d in target_defines(world, t))
    reads = f"read_liberty -lib {rel(lib_used)}\n" + "\n".join(f"read_verilog{defs} -sv {f}" for f in files)
    ys = f"""{reads}
hierarchy -check -top {top}
synth -top {top} -flatten
dfflibmap -liberty {rel(lib_used)}
abc -D {period_ps} -liberty {rel(lib_used)} -script {rel(bd / 'abc.script')}
hilomap -singleton -hicell {pdk['tie']['hi']} -locell {pdk['tie']['lo']}
opt_clean -purge
tee -o {rel(bd / 'stat.txt')} stat -liberty {rel(lib_used)}
write_verilog -noattr -noexpr -nohex -nodec {rel(bd / 'netlist.v')}
"""
    # Timing-driven mapping with fanout buffering (max fanout from the PDK
    # limits), as place and route would add: without it one reset inverter
    # drives every flip-flop and the timing is meaningless.
    fo = pdk["limits"]["max_fanout"]
    (bd / "abc.script").write_text(
        f"strash; dch; map -D {period_ps}; topo; stime -c; "
        f"buffer -c -N {fo}; upsize -c -D {period_ps}; dnsize -c -D {period_ps}; stime -p\n")
    (bd / "synth.ys").write_text(ys)
    yosys = shutil.which("yosys")
    r = subprocess.run([yosys, "-q", "-s", rel(bd / "synth.ys")], cwd=ROOT,
                       capture_output=True, text=True)
    if r.returncode:
        raise SystemExit(f"yosys failed:\n{r.stderr[-3000:]}")
    stat = (bd / "stat.txt").read_text()
    area = float(re.search(r"Chip area for (?:top )?module.*?:\s*([\d.]+)", stat).group(1))
    cells = int(re.search(r"Number of cells:\s*(\d+)", stat).group(1))
    flops = sum(int(n) for c, n in re.findall(r"^\s+(\S*(?:df|dl)\S*)\s+(\d+)\s*$", stat, re.M)
                if re.search(r"(?:__|^sg13g2_)(s?df|dfx|dfr|dfs|dfb|dfrtp|dfstp|dfxtp|dfrbp|sdf)", c) or "dff" in c.lower())
    ver = subprocess.run([yosys, "-V"], capture_output=True, text=True).stdout.strip().split(" (")[0]
    w, h = t["floorplan"]["die_um"]
    return {
        "tool": ver, "pdk_label": label, "liberty": lib.name,
        "command": f"python3 syn/targets/tapeout.py synth {t['_stem']} --pdk-root $PDK_ROOT",
        "top": top, "area_um2": round(area, 1), "cells": cells, "flops": flops,
        "util_pct": round(100.0 * area / (w * h), 2),
    }


def merged_librelane(world: dict, t: dict) -> dict:
    """The LibreLane settings a target's core config gets beyond the basics:
    the PDK's, then the inherited Tiny Tapeout ones, then its own."""
    cfg = {}
    cfg.update(world["pdks"][t["pdk"]].get("librelane", {}))
    cfg.update(inherited_tt(world, t))
    cfg.update(t.get("librelane", {}))
    add_design_defines(cfg, t)
    return cfg


def target_defines(world: dict, t: dict) -> list[str]:
    return list(merged_librelane(world, t).get("VERILOG_DEFINES", []))


# --------------------------------------------------------------------------
# gate-level simulation
# --------------------------------------------------------------------------

def gl_netlist_default(t: dict) -> Path:
    return build_dir(t) / "netlist.v"


def gl_replaced_rtl(t: dict) -> str:
    """The RTL file a netlist stands in for: the macro top, or a carrier's core."""
    if t["kind"] == "carrier":
        return core_rtl_path(t)
    return t["design"]["files"][-1]


def gl_bench_defines(world: dict, t: dict) -> list[str]:
    """Which copies of the chip the lockstep bench builds: the Tiny Tapeout
    RTL always, plus the one this netlist belongs to."""
    if t["kind"] == "macro":
        own = ["TB_NO_CAR", "TB_NO_OPF"]
    else:
        frame = t["carrier"]["frame"]
        own = ["TB_NO_OPF"] if frame.startswith("caravel") else ["TB_NO_CAR"]
    return own + list(t.get("lockstep", {}).get("defines", []))


def gl_bench_vars(t: dict) -> list[str]:
    """make variables a target's [lockstep] table sets for the bench: extra
    RTL (GL_RTL, e.g. the modes units the reference needs) and the programs
    (GL_PROGS). A target without the table passes none, so the bench runs
    its own defaults."""
    ls = t.get("lockstep", {})
    out = []
    if ls.get("rtl"):
        out.append("GL_RTL=" + " ".join(f"../{f}" for f in ls["rtl"]))
    if ls.get("programs"):
        out.append("GL_PROGS=" + " ".join(ls["programs"]))
    return out


def pdk_dir(pdk_root: Path, name: str) -> Path:
    """<pdk_root>/<name>, or the one copy Ciel keeps under
    <pdk_root>/ciel/<family>/versions/<hash>/<name> when nothing is enabled."""
    if (pdk_root / name).exists():
        return pdk_root / name
    found = sorted(pdk_root.glob(f"ciel/*/versions/*/{name}"))
    if len(found) == 1:
        return found[0]
    if found:
        print(f"{name}: {len(found)} Ciel versions under {pdk_root}; enable one: " + ", ".join(map(str, found)))
    return pdk_root / name


def run_glsim(world: dict, t: dict, pdk_root: Path, netlist: Path, mutate: str = "",
              xtrace: bool = False) -> int:
    """Gate-level lockstep: make -C test targets-gl with this netlist on the
    PDK's own cell models. Returns the bench's exit status. With xtrace the
    bench also dumps the netlist's instance until its first mismatch and,
    if it failed, the X is traced back (gl_xtrace)."""
    pdk = world["pdks"][t["pdk"]]
    models = [pdk_dir(pdk_root, t["pdk"]) / m for m in pdk.get("gl_models", [])]
    if not models:
        print(f"{t['pdk']}: no gl_models in pdks.toml")
        return 2
    for m in models:
        if not m.exists():
            print(f"missing cell model {m}")
            return 2
    if not netlist.exists():
        print(f"missing netlist {netlist}")
        return 2
    if pdk.get("gl_drive_delayed"):
        models = [gl_drive_delayed(m, build_dir(t)) for m in models]
    nl = netlist
    if mutate:
        nl = build_dir(t) / f"netlist_mut_{mutate}.v"
        outs = xt_cell_outputs(models) if mutate.startswith("net-stuck:") else None
        nl.write_text(gl_mutate(netlist.read_text(), mutate, t, outs))
    defs = [f"-D{d}" for d in pdk.get("gl_defines", []) + gl_bench_defines(world, t)]
    extra = []
    scope = gl_scope(world, t) if xtrace else ""
    vcd = ROOT / "test" / "xtrace.vcd"
    if scope:
        dump = build_dir(t) / "xdump.v"
        dump.write_text("module xdump;\n"
                        f"  initial begin $dumpfile(\"xtrace.vcd\"); $dumpvars(2, {scope}); end\n"
                        "  always @(tb_targets.mism) if (tb_targets.mism > 0) begin #30; $finish; end\n"
                        "endmodule\n")
        extra, defs = [dump], defs + ["-s", "xdump"]
        vcd.unlink(missing_ok=True)
    cmd = ["make", "-s", "--no-print-directory", "-C", "test", "targets-gl",
           f"GL_NL={nl.resolve()}",
           "GL_MODELS=" + " ".join(str(m.resolve()) for m in models + extra),
           "GL_DEFS=" + " ".join(defs),
           f"GL_EXCLUDE=../{gl_replaced_rtl(t)}"] + gl_bench_vars(t)
    print("$ " + " ".join(cmd), flush=True)
    rc = subprocess.run(cmd, cwd=ROOT).returncode
    if scope and rc and vcd.exists():
        for line in gl_xtrace(vcd, nl, scope, models):
            print(line, flush=True)
    if scope:
        vcd.unlink(missing_ok=True)
    return rc


def gl_scope(world: dict, t: dict) -> str:
    """The bench's hierarchical path to the instance the netlist stands in
    for (test/tb_targets.sv; a carrier's core sits inside its wrapper)."""
    tb = (ROOT / "test" / "tb_targets.sv").read_text()
    top, _ = synth_top(world, t)
    path = []
    if t["kind"] == "carrier":
        for f in sorted((ROOT / "src" / "targets").glob("*.sv")):
            txt = f.read_text()
            m = re.search(rf"^\s*{re.escape(top)}\s+(?:#\(.*?\)\s*)?(\w+)\s*\(", txt, re.M | re.S)
            mod = re.search(r"^\s*module\s+(\w+)", txt, re.M)
            if m and mod and mod.group(1) != top:
                path, top = [m.group(1)], mod.group(1)
                break
        else:
            return ""
    m = re.search(rf"^\s*{re.escape(top)}\s+(?:#\(.*?\)\s*)?(\w+)\s*\(", tb, re.M | re.S)
    return ".".join(["tb_targets", m.group(1)] + path) if m else ""


def gl_xtrace(vcd: Path, netlist: Path, scope: str, models: list[Path]) -> list[str]:
    """The first X on an output of the dumped instance after reset, walked
    back through the netlist (xt_trace)."""
    outs = xt_cell_outputs(models)
    insts, drivers = xt_parse_netlist(netlist.read_text(), outs)
    sig = xt_parse_vcd(vcd, scope)
    rel = next((tt for tt, vv in sig.get(("", "rst_n"), []) if vv == "1"), None)
    if rel is None:
        rel = next((tt for tt, vv in sig.get(("", "rst"), []) if vv == "0"), 0)
    first = None
    port_outs = set()
    for m in re.finditer(r"\boutput\s+(?:wire\s+|reg\s+)?(?:\[(\d+):(\d+)\]\s*)?(\\\S+\s|[A-Za-z_]\w*)",
                         netlist.read_text()):
        name = xt_norm(m.group(3))
        if m.group(1) is None:
            port_outs.add(name)
        else:
            hi, lo = int(m.group(1)), int(m.group(2))
            port_outs |= {f"{name}[{i}]" for i in range(min(hi, lo), max(hi, lo) + 1)}
    for (sc, name), ch in sig.items():
        if sc or name not in port_outs:
            continue
        for tt, vv in ch:
            if tt > rel and vv in "xz":
                if first is None or tt < first[0]:
                    first = (tt, name)
                break
    lines = [f"X trace ({scope}, {len(insts)} instances): reset released at {rel} ps; "
             f"first X on an output: {first[1] + ' at ' + str(first[0]) + ' ps' if first else 'none'}"]
    if first:
        lines += xt_trace(insts, drivers, sig, first[1], first[0])
    return lines




# --------------------------------------------------------------------------
# X trace: when the gate-level bench sees an X the RTL does not have, walk
# the routed netlist back from the first X output to where the X came from
# (a flip-flop never loaded since time 0, a cell whose output went X with
# every input known, a constant X, or a top input). Diagnostics only: it
# reads a VCD of the netlist's instance and changes no verdict.
# --------------------------------------------------------------------------

def xt_cell_outputs(models):
    """module name -> set of output port names, from the cell model files."""
    outs = {}
    for m in models:
        cur = None
        for line in Path(m).read_text(errors="replace").splitlines():
            mm = re.match(r"\s*module\s+(\S+?)\s*[(;#]", line)
            if mm:
                cur = mm.group(1)
                outs.setdefault(cur, set())
                continue
            if cur:
                mo = re.match(r"\s*output\s+(?:reg\s+|wire\s+)?([^;]+);", line)
                if mo:
                    for p in mo.group(1).split(","):
                        p = p.strip().split()[-1] if p.strip() else ""
                        if p:
                            outs[cur].add(p)
                if re.match(r"\s*endmodule", line):
                    cur = None
    return outs


def xt_norm(name):
    name = name.strip()
    if name.startswith("\\"):
        name = name[1:]
    return re.sub(r"\s+\[", "[", name.strip())


def xt_parse_netlist(text, outs):
    """instances: name -> (cell, {pin: net}); drivers: net -> (inst, pin)."""
    text = re.sub(r"//[^\n]*", "", text)
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    insts, drivers = {}, {}
    body = text
    for m in re.finditer(r"(?m)^\s*(\\?\S+)\s+(\\\S+\s|[A-Za-z_][\w$]*)\s*\(\s*\.(.*?)\)\s*;", body, flags=re.S):
        cell, inst, conns = m.group(1), xt_norm(m.group(2)), "." + m.group(3) + ")"
        if cell in ("module", "input", "output", "wire", "assign", "inout"):
            continue
        pins = {}
        for pm in re.finditer(r"\.(\w+)\s*\(\s*((?:\\\S+\s)?[^()]*?)\s*\)", conns):
            pins[pm.group(1)] = xt_norm(pm.group(2))
        insts[inst] = (cell, pins)
        for p, n in pins.items():
            if p in outs.get(cell, ()):
                drivers[n] = (inst, p)
    for m in re.finditer(r"assign\s+(\\\S+\s|[^=\s]+)\s*=\s*(\\\S+\s|[^;\s]+)\s*;", body):
        lhs, rhs = xt_norm(m.group(1)), xt_norm(m.group(2))
        insts["assign:" + lhs] = ("assign", {"A": rhs, "X": lhs})
        drivers[lhs] = ("assign:" + lhs, "X")
    return insts, drivers


def xt_parse_vcd(path, scope_prefix):
    """{(scope, var): [(time, value)]} for scopes under scope_prefix, scalar
    vars plus vector bits as var[i]."""
    ids, sig = {}, {}
    stack = []
    t = 0
    pre = scope_prefix.split(".")
    with open(path) as f:
        in_defs = True
        for line in f:
            if in_defs:
                tok = line.split()
                if not tok:
                    continue
                if tok[0] == "$scope":
                    stack.append(xt_norm(" ".join(tok[2:-1])))
                elif tok[0] == "$upscope":
                    stack.pop()
                elif tok[0] == "$var":
                    width, code = int(tok[2]), tok[3]
                    rest = tok[4:-1]
                    name = xt_norm(rest[0])
                    rng = rest[1] if len(rest) > 1 else ""
                    if stack[:len(pre)] != pre:
                        continue
                    sc = ".".join(stack[len(pre):])
                    lsb = 0
                    mr = re.match(r"\[(\d+):(\d+)\]", rng)
                    if mr:
                        lsb = int(mr.group(2))
                    elif re.match(r"\[(\d+)\]", rng):
                        name = name + rng
                    ids.setdefault(code, []).append((sc, name, width, lsb, int(mr.group(1)) if mr else None))
                elif tok[0] == "$enddefinitions":
                    in_defs = False
                continue
            line = line.strip()
            if not line:
                continue
            c = line[0]
            if c == "#":
                t = int(line[1:])
            elif c in "01xzXZ":
                code = line[1:]
                for (sc, name, w, lsb, msb) in ids.get(code, ()):
                    sig.setdefault((sc, name), []).append((t, c.lower()))
            elif c in "bB":
                val, code = line[1:].split()
                for (sc, name, w, lsb, msb) in ids.get(code, ()):
                    val2 = val.lower().rjust(w, val[0].lower() if val[0].lower() in "xz" else "0")
                    if w == 1:
                        sig.setdefault((sc, name), []).append((t, val2[-1]))
                    else:
                        hi = msb if msb is not None else w - 1
                        for i in range(w):
                            bit = hi - i if hi >= lsb else hi + i
                            sig.setdefault((sc, f"{name}[{bit}]"), []).append((t, val2[i]))
    return sig


def xt_value_at(ch, t, before=False):
    """value of a change list at time t (after the events at t, or before)."""
    v = "x"
    for (tt, vv) in ch:
        if tt < t or (tt == t and not before):
            v = vv
        else:
            break
    return v


def xt_onset(ch, t):
    """start of the X/Z interval containing time t."""
    start = None
    for (tt, vv) in ch:
        if tt > t:
            break
        if vv in "xz":
            if start is None:
                start = tt
        else:
            start = None
    return start if start is not None else 0


XT_SEQ_CLK = ("CLK", "GATE", "GATE_N", "CLK_N")


def xt_trace(insts, drivers, sig, net, t, limit=20000, show=8):
    """Breadth-first walk back from an X on net at time t through every
    input that is X when the cell's output turned X. Leaves are
      ORIGIN    a cell whose output went X while every input was known, or
                an input tied to a constant X
      UNINIT    a flip-flop whose output has been X since time 0
      INPUT     a top-level input
    Prints the chain to each of the first leaves found."""
    parent = {}
    info = {}
    leaves = []
    q = collections.deque([(net, t)])
    parent[(net, t)] = None
    while q and len(parent) < limit:
        node = q.popleft()
        n, tt = node
        if n not in drivers:
            kind = "CONST-X" if re.match(r"\d*'b[xz]", n) else "INPUT"
            leaves.append((kind, node))
            info[node] = f"{n} ({'constant X' if kind == 'CONST-X' else 'top input'})"
            continue
        inst, opin = drivers[n]
        cell, pins = insts[inst]
        ch = sig.get((inst, opin))
        on = xt_onset(ch, tt) if ch else tt
        seq = next((p for p in XT_SEQ_CLK if p in pins), None)
        # a flop loaded the X at the clock edge one unit before its onset;
        # a combinational cell is X now because an input is X now
        tv = (on - 1 if on > 0 else 0) if seq else tt
        vals = {}
        for p, pn in pins.items():
            c = sig.get((inst, p))
            vals[p] = xt_value_at(c, tv) if c else "?"
        desc = " ".join(f"{p}={v}" + (f"({pins[p]})" if seq and p != opin else "") for p, v in sorted(vals.items()))
        info[node] = f"t={on}ps {inst} ({cell}) .{opin} X  [{desc}]  net {n}"
        if seq and on == 0 and all(v in "xz" for (_, v) in (ch or [(0, "x")])):
            leaves.append(("UNINIT", node))
            continue
        outs = xt_outs_of(cell, pins, drivers, inst)
        xin = [p for p in pins if p not in outs and vals.get(p, "?") in "xz"]
        if not xin:
            leaves.append(("ORIGIN", node))
            continue
        if seq and on == 0:
            leaves.append(("UNINIT", node))
            continue
        for p in xin:
            nn = (pins[p], tv)
            if re.match(r"\d*'b[xz]", pins[p]):
                nn = (pins[p], tv)
            if nn not in parent:
                parent[nn] = node
                q.append(nn)
    order = {"ORIGIN": 0, "CONST-X": 0, "INPUT": 1, "UNINIT": 2}
    leaves.sort(key=lambda l: order[l[0]])
    kinds = {}
    for k, _ in leaves:
        kinds[k] = kinds.get(k, 0) + 1
    lines = [f"  walked {len(parent)} X nets; leaves: " + ", ".join(f"{k} {v}" for k, v in sorted(kinds.items()))]
    done = 0
    for kind, node in leaves:
        if done >= show:
            break
        done += 1
        chain = []
        x = node
        while x is not None:
            chain.append(info.get(x, str(x)))
            x = parent[x]
        lines.append(f"  [{kind}] chain from the leaf to the output:")
        lines += ["    " + c for c in chain]
    return lines


def xt_outs_of(cell, pins, drivers, inst):
    return {p for p, n in pins.items() if drivers.get(n) == (inst, p)}


def gl_drive_delayed(model: Path, bd: Path) -> Path:
    """A copy of a cell model in which every timing-check 'delayed_X' wire is
    driven by X. Some vendor models (IHP SG13G2 at the pinned commit) feed
    their flip-flops only from the delayed copies that $setuphold creates;
    Icarus Verilog does not create them ("Timing checks are not supported
    and delayed signal ... will not be driven"), so every flop stays X. With
    zero-delay timing checks the delayed copy is the signal itself."""
    out = bd / ("drive_delayed_" + model.name)
    res, cur = [], []
    for line in model.read_text().splitlines(keepends=True):
        m = re.match(r"\s*wire\s+(delayed_\w+(?:\s*,\s*delayed_\w+)*)\s*;", line)
        if m:
            cur += [w.strip() for w in m.group(1).split(",")]
        if re.match(r"\s*endmodule\b", line) and cur:
            res += [f"\tassign {w} = {w[len('delayed_'):]};\n" for w in cur]
            cur = []
        res.append(line)
    out.write_text("".join(res))
    return out


def gl_mutate(text: str, how: str, t: dict, outs: dict | None = None) -> str:
    """Break a netlist on purpose; the gate-level bench must then fail.
    inv-to-buf  every inverter cell becomes the PDK's buffer of the same
                drive (the cells keep their pin names: A in, Y or X out)
    port-stuck  the first output bit of the top is tied to 0
    net-stuck:NET[i]  every cell input and assign that reads the internal
                net bit NET[i] (a flattened hierarchical name, as Yosys
                keeps it for a register) reads 0 instead; its driver is left
                driving nothing. outs: cell -> output pins (xt_cell_outputs),
                so the driver's own pin is told from the loads."""
    if how.startswith("net-stuck:"):
        mb = re.fullmatch(r"([A-Za-z_][\w.$]*)\[(\d+)\]", how[len("net-stuck:"):])
        if not mb:
            raise SystemExit(f"{how}: name one bit, NET[i]")
        net = r"\\" + re.escape(mb.group(1)) + r"\s*\[" + mb.group(2) + r"\]\s*"
        outs = outs or {}
        n_load = n_drv = 0
        res = []
        for inst in re.split(r"(?<=;)", text):
            m = re.match(r"\s*(\\?\S+)\s", inst)
            cell = m.group(1) if m else ""
            if re.match(r"\s*assign\b", inst):
                new, k = re.subn(r"(=\s*)" + net + r"(?=;)", r"\g<1>1'b0", inst)
                n_load += k
                res.append(new)
                continue

            def pin(mm):
                nonlocal n_load, n_drv
                if mm.group(1) in outs.get(cell, ()):
                    n_drv += 1
                    return mm.group(0)
                n_load += 1
                return f".{mm.group(1)}(1'b0)"
            res.append(re.sub(r"\.(\w+)\(\s*" + net + r"\)", pin, inst))
        if n_drv != 1 or n_load == 0:
            raise SystemExit(f"{how}: found {n_drv} drivers and {n_load} loads of that net in the netlist")
        return "".join(res)
    if how == "inv-to-buf":
        n = 0
        # sky130 inv_N (A,Y) -> buf_N (A,X); gf180 invz is tri-state, skip it;
        # gf180 inv_N (I,ZN) -> buf_N (I,Z); IHP sg13g2_inv_N (A,Y) -> buf_N (A,X)
        rules = [(r"sky130_fd_sc_hd__inv_(\d+)(\s+\S+\s*\()", r"sky130_fd_sc_hd__buf_\1\2", ".Y(", ".X("),
                 (r"gf180mcu_fd_sc_mcu7t5v0__inv_(\d+)(\s+\S+\s*\()", r"gf180mcu_fd_sc_mcu7t5v0__buf_\1\2", ".ZN(", ".Z("),
                 (r"sg13g2_inv_(\d+)(\s+\S+\s*\()", r"sg13g2_buf_\1\2", ".Y(", ".X(")]
        out = []
        for inst in re.split(r"(?<=;)", text):
            for rx, rp, po, pn in rules:
                if re.search(rx, inst):
                    inst = re.sub(rx, rp, inst).replace(po, pn)
                    n += 1
                    break
            out.append(inst)
        if n == 0:
            raise SystemExit("inv-to-buf: no inverter in the netlist")
        return "".join(out)
    if how == "port-stuck":
        # the widest output port of the top (the pin bus) is cut from every
        # driver and tied low
        outs = [(int(m.group(1)) - int(m.group(2)) + 1 if m.group(1) else 1, m.group(3))
                for m in re.finditer(r"^\s*output\s+(?:wire\s+)?(?:\[(\d+):(\d+)\]\s+)?([A-Za-z_]\w*)\s*[;,]", text, re.M)]
        if not outs:
            raise SystemExit("port-stuck: no output port")
        width, port = max(outs)
        rx = re.escape(port) + r"(?:\s*\[\d+\])?(?![\w\[])"
        cut = re.sub(r"\.(\w+)\(\s*" + rx + r"\s*\)", r".\1()", text)
        cut = re.sub(r"^\s*assign\s+" + rx + r"\s*=.*?;\s*$", "", cut, flags=re.M | re.S)
        cut = re.sub(r"(\n\s*endmodule)", f"\n  assign {port} = {width}'d0;\\1", cut, count=1)
        return cut
    if how == "clock-tree":
        # not a break: every use of the clock port inside the netlist goes
        # through 8 more zero-delay buffers, so each flip-flop sees the edge
        # a few delta cycles later. The bench must not care (an input that
        # changes in the same time step as the edge is a race, see
        # tb_targets.sv where rst_n is released).
        clk = gl_clock_net(t)
        rx = r"\.(\w+)\(\s*" + re.escape(clk) + r"\s*\)"
        if not re.search(rx, text):
            raise SystemExit(f"clock-tree: no pin on {clk}")
        cut = re.sub(rx, r".\1(xt_clk_8)", text)
        chain = "".join(f"  wire xt_clk_{i};\n  buf (xt_clk_{i}, {'xt_clk_' + str(i - 1) if i > 1 else clk});\n"
                        for i in range(1, 9))
        return re.sub(r"(\n\s*endmodule)", "\n" + chain.rstrip("\n") + r"\1", cut, count=1)
    raise SystemExit(f"unknown netlist mutant {how}")


def gl_target_mutants(t: dict) -> tuple:
    """GL_MUTANTS, then the target's own ([lockstep] netlist_mutants, e.g.
    a mode register bit stuck), each of which must fail the bench."""
    return GL_MUTANTS + tuple(t.get("lockstep", {}).get("netlist_mutants", []))


def gl_mutant_suite(world: dict, t: dict, pdk_root: Path, nl: Path) -> bool:
    """glsim --mutants: every netlist mutant must fail the bench and every
    GL_SAME variant must pass it. A mutant that cannot be applied (its net
    is not in the netlist) counts as not caught."""
    muts = gl_target_mutants(t)
    caught = 0
    for m in muts:
        try:
            r = run_glsim(world, t, pdk_root, nl, mutate=m)
        except SystemExit as ex:
            print(f"  netlist mutant {m}: NOT APPLIED ({ex})")
            continue
        caught += r != 0
        print(f"  netlist mutant {m}: {'caught' if r else 'SURVIVED'}", flush=True)
    print(f"glsim mutants: {caught}/{len(muts)} caught")
    same = 0
    for m in GL_SAME:
        r = run_glsim(world, t, pdk_root, nl, mutate=m)
        same += r == 0
        print(f"  netlist variant {m}: {'same result' if r == 0 else 'CHANGED THE RESULT'}", flush=True)
    print(f"glsim variants: {same}/{len(GL_SAME)} unchanged")
    return caught == len(muts) and same == len(GL_SAME)


def gl_clock_net(t: dict) -> str:
    """The clock's net name inside the netlist the bench simulates."""
    if t["kind"] == "carrier":
        return t["carrier"].get("clock", "clk")
    return t["design"].get("clock_port", "clk")


GL_MUTANTS = ("inv-to-buf", "port-stuck")
# Netlist changes that must NOT change the result (glsim --mutants): each
# one must still pass the bench.
GL_SAME = ("clock-tree",)


def mark_dont_use(lib: Path, excl: Path, out: Path):
    pats = [l.strip() for l in excl.read_text().splitlines()
            if l.strip() and not l.lstrip().startswith("#")]
    rx = [re.compile("^" + p.replace("*", ".*") + "$") for p in pats]
    res = []
    for line in lib.read_text().splitlines(keepends=True):
        res.append(line)
        m = re.match(r'\s*cell\s*\(\s*"?([A-Za-z0-9_]+)"?\s*\)\s*\{', line)
        if m and any(r.match(m.group(1)) for r in rx):
            res.append("    dont_use : true;\n")
    out.write_text("".join(res))


def run_sta(world: dict, t: dict, pdk_root: Path) -> dict:
    pdk = world["pdks"][t["pdk"]]
    top, _ = synth_top(world, t)
    bd = build_dir(t)
    nl = bd / "netlist.v"
    if not nl.exists():
        raise SystemExit("run `synth` first")
    sta = shutil.which("sta") or os.environ.get("STA_BIN")
    if not sta:
        raise SystemExit("OpenSTA (`sta`) is needed; set STA_BIN")
    P = t["design"]["clock_period_ns"]
    io = t["design"].get("io_delay_pct", 20) / 100.0
    clk = t["design"].get("clock_port", "clk")
    if t["kind"] == "carrier":
        fr = world["frames"][t["carrier"]["frame"]]
        clk = f"{fr['pad_in']}[{clock_pad(t)}]" if clock_pad(t) is not None else t["carrier"]["clock"]
    corners = {}
    for tag in ("tt", "ss", "ff"):
        pvt = pdk["lib_pvt"][tag]
        lib = liberty(pdk_root, t["pdk"], pdk, pvt)
        tcl = f"""read_liberty {lib}
read_verilog {nl}
link_design {top}
create_clock -name clk -period {P} [get_ports {{{clk}}}]
set_clock_uncertainty 0.25 [get_clocks clk]
set ins [delete_from_list [all_inputs] [get_ports {{{clk}}}]]
set_input_delay {P * io:.4f} -clock clk $ins
set_output_delay {P * io:.4f} -clock clk [all_outputs]
set_driving_cell -lib_cell {pdk['driving_cell']['cell']} -pin {pdk['driving_cell']['pin']} $ins
set_load {pdk['output_load_pf']} [all_outputs]
puts "SETUP [sta::format_time [sta::worst_slack_cmd max] 4]"
puts "HOLD [sta::format_time [sta::worst_slack_cmd min] 4]"
set p [find_timing_paths -from [all_registers -clock_pins] -to [all_registers -data_pins] -path_delay max -group_path_count 1]
foreach path $p {{ puts "R2R [sta::format_time [$path slack] 4] [sta::format_time [$path data_required_time] 4] [sta::format_time [$path data_arrival_time] 4]" }}
report_checks -path_delay max -format full -digits 3 > {bd}/sta_{tag}_max.rpt
exit
"""
        (bd / f"sta_{tag}.tcl").write_text(tcl)
        r = subprocess.run([sta, "-no_init", "-no_splash", "-exit", str(bd / f"sta_{tag}.tcl")],
                           capture_output=True, text=True)
        txt = r.stdout + r.stderr
        try:
            setup = float(re.search(r"^SETUP\s+(-?[\d.]+)", txt, re.M).group(1))
            hold = float(re.search(r"^HOLD\s+(-?[\d.]+)", txt, re.M).group(1))
            s2, req, arr = (float(x) for x in re.search(r"^R2R\s+(-?[\d.]+)\s+(-?[\d.]+)\s+(-?[\d.]+)", txt, re.M).groups())
        except AttributeError:
            raise SystemExit(f"OpenSTA output not understood:\n{txt[-3000:]}")
        # the register-to-register path delay the clock must cover: the
        # period minus the slack of the worst such path
        corners[f"nom_{pvt}"] = {"setup_ws_ns": round(setup, 3), "hold_ws_ns": round(hold, 3),
                                 "reg2reg_ns": round(P - s2, 3)}
    ver = subprocess.run([sta, "-version"], capture_output=True, text=True).stdout.strip()
    return {"tool": f"OpenSTA {ver}", "period_ns": P, "io_delay_pct": int(io * 100),
            "command": f"python3 syn/targets/tapeout.py sta {t['_stem']} --pdk-root $PDK_ROOT",
            "corners": corners}


# --------------------------------------------------------------------------
# frames
# --------------------------------------------------------------------------

def parse_def_pins(text: str, die_um: list) -> dict:
    """{pin: [side, position along that side in um]} for every signal pin of
    a frame's floorplan template. The side is the die edge the pin sits on
    (W, E, S, N); the position is its centre along that edge. Supply pins
    (several ports, or + USE POWER/GROUND) are left out."""
    m = re.search(r"UNITS DISTANCE MICRONS (\d+)", text)
    dbu = int(m.group(1)) if m else 1000
    body = text[text.index("\nPINS "):text.index("END PINS")]
    out = {}
    for blk in re.split(r"\n\s*-\s+", body)[1:]:
        name = blk.split()[0]
        if blk.count("+ PORT") > 1 or re.search(r"\+ USE (POWER|GROUND)", blk):
            continue
        r = re.search(r"\+ LAYER \S+ \( (-?\d+) (-?\d+) \) \( (-?\d+) (-?\d+) \)", blk)
        pl = re.search(r"\+ (?:PLACED|FIXED) \( (-?\d+) (-?\d+) \)", blk)
        if not r or not pl:
            continue
        x0, y0, x1, y1 = (int(v) for v in r.groups())
        px, py = (int(v) for v in pl.groups())
        cx, cy = (px + (x0 + x1) / 2) / dbu, (py + (y0 + y1) / 2) / dbu
        w, h = die_um
        dist = {"W": abs(cx), "E": abs(cx - w), "S": abs(cy), "N": abs(cy - h)}
        side = min(dist, key=dist.get)
        out[name] = [side, round(cy if side in "WE" else cx, 3)]
    return dict(sorted(out.items()))


def parse_ports(text: str, module: str, defines: dict) -> dict:
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    text = re.sub(r"//[^\n]*", "", text)
    m = re.search(rf"module\s+{module}\s*(#\s*\((.*?)\))?\s*\((.*?)\)\s*;", text, re.S)
    if not m:
        raise SystemExit(f"module {module} not found")
    params = re.sub(r"\s+", " ", m.group(2)).strip() if m.group(2) else ""
    body = m.group(3)
    ports, power = [], False
    for raw in re.split(r"[,\n]", body):
        s = raw.strip()
        if not s:
            continue
        if s.startswith("`ifdef USE_POWER_PINS"):
            power = True
            continue
        if s.startswith("`endif"):
            power = False
            continue
        pm = re.fullmatch(r"(input|output|inout)\s+(?:wire\s+|reg\s+)?(?:\[([^\]:]+):([^\]]+)\]\s*)?([A-Za-z_]\w*)", s)
        if not pm:
            raise SystemExit(f"cannot parse port {s!r}")
        d, msb, lsb, name = pm.groups()

        def ev(x):
            x = x.strip()
            x = re.sub(r"`(\w+)", lambda m: str(defines[m.group(1)]), x)
            return int(eval(x, {"__builtins__": {}}))
        ports.append({"name": name, "dir": d,
                      "msb": ev(msb) if msb else 0, "lsb": ev(lsb) if lsb else 0,
                      "vector": msb is not None, "power": power})
    return {"params": params, "ports": ports}


def refresh_frames(world: dict) -> int:
    out = {}
    for name, fr in world["frames"].items():
        with tempfile.TemporaryDirectory() as td:
            def fetch(repo, commit, path):
                d = Path(td) / re.sub(r"\W", "_", repo)
                if not d.exists():
                    subprocess.run(["git", "clone", "-q", "--filter=blob:none", "--no-checkout", repo, str(d)], check=True)
                return subprocess.run(["git", "-C", str(d), "show", f"{commit}:{path}"],
                                      check=True, capture_output=True, text=True).stdout
            dtext = fetch(fr["defines_repo"], fr["defines_commit"], fr["defines_file"])
            defs = {}
            for k, v in re.findall(r"`define[ \t]+(\w+)[ \t]+([^\n/]+)", dtext):
                defs[k] = v.strip()
            for _ in range(4):
                for k in defs:
                    defs[k] = re.sub(r"`(\w+)", lambda m: f"({defs[m.group(1)]})" if m.group(1) in defs else m.group(0), defs[k])
            num = {}
            for k, v in defs.items():
                try:
                    num[k] = int(eval(v, {"__builtins__": {}}))
                except Exception:
                    pass
            text = fetch(fr["repo"], fr["commit"], fr["file"])
            got = parse_ports(text, fr["module"], num)
            got["source"] = f"{fr['repo']}/blob/{fr['commit']}/{fr['file']}"
            # where each signal pin meets the frame edge, from the fixed
            # floorplan template: the carrier core puts its own pin opposite
            got["pins"] = parse_def_pins(fetch(fr["repo"], fr["commit"], fr["def_template"]),
                                         fr["die_um"])
            got["pins_source"] = f"{fr['repo']}/blob/{fr['commit']}/{fr['def_template']}"
            out[name] = got
    (FLOW / "frames.json").write_text(json.dumps(out, indent=1) + "\n")
    print(f"wrote {FLOW / 'frames.json'}: " + ", ".join(f"{k} {len(v['ports'])} ports" for k, v in out.items()))
    return 0


# --------------------------------------------------------------------------
# hardening (LibreLane) and signoff
# --------------------------------------------------------------------------

def print_gates(rows) -> bool:
    ok = all(r[2] for r in rows)
    for g, what, passed, detail in rows:
        print(f"  {'PASS' if passed else 'FAIL'}  {g}  {what:<36} {detail}")
    print(f"signoff: {sum(r[2] for r in rows)}/{len(rows)} gates pass -> {'PASS' if ok else 'FAIL'}")
    return ok


def template_def_name(frame: str, fr: dict) -> str:
    """The floorplan template a frame's wrapper stage reads, under targets/.upstream/."""
    if fr.get("template_power_pins") or fr.get("template_pin_extend_um"):
        return f"{frame}.template.def"
    return f"{frame}/{fr['def_template']}"


def mark_power_pins(def_text: str, pins: list[str]) -> str:
    """The template with each named pin declared + SPECIAL + USE POWER (or
    GROUND for vss*). Nothing else changes: same pins, same shapes, same places."""
    out, in_pins, marked = [], False, set()
    for line in def_text.splitlines(keepends=True):
        st = line.strip()
        if st.startswith("PINS "):
            in_pins = True
        elif st.startswith("END PINS"):
            in_pins = False
        m = re.match(r"(\s*- (\S+) \+ NET (\S+))(.*)$", line.rstrip("\n")) if in_pins else None
        if m and m.group(2) in pins:
            if "+ USE " in m.group(4):
                raise SystemExit(f"template pin {m.group(2)} already has a USE")
            use = "GROUND" if m.group(2).startswith("vss") else "POWER"
            line = f"{m.group(1)} + SPECIAL + USE {use}{m.group(4)}\n"
            marked.add(m.group(2))
        out.append(line)
    missing = set(pins) - marked
    if missing:
        raise SystemExit(f"template has no pin named {sorted(missing)}")
    return "".join(out)


PIN_SHAPE = re.compile(r"(\s*\+ LAYER \S+ )\( (-?\d+) (-?\d+) \) \( (-?\d+) (-?\d+) \)"
                       r"(\s*\+ (?:PLACED|FIXED) )\( (-?\d+) (-?\d+) \) N(.*)$")


def extend_template_pins(def_text: str, die_um: list, um: float) -> str:
    """The template with every pin shape that sits on a die edge lengthened
    by `um` towards the die centre: its outer end, width, layer and place
    stay. A shape not on an edge, or not in orientation N, stops it."""
    ext = round(um * 1000)
    dx, dy = (round(v * 1000) for v in die_um)
    out, in_pins, n = [], False, 0
    for line in def_text.splitlines(keepends=True):
        st = line.strip()
        if st.startswith("PINS "):
            in_pins = True
        elif st.startswith("END PINS"):
            in_pins = False
        m = PIN_SHAPE.match(line.rstrip("\n")) if in_pins else None
        if in_pins and "+ LAYER" in line and not m:
            raise SystemExit(f"template pin shape not understood: {st}")
        if m:
            pre, x0, y0, x1, y1, mid, px, py, post = m.groups()
            x0, y0, x1, y1, px, py = (int(v) for v in (x0, y0, x1, y1, px, py))
            if px < 0:
                x1 += ext                     # west edge
            elif px > dx:
                x0 -= ext                     # east edge
            elif py < 0:
                y1 += ext                     # south edge
            elif py > dy:
                y0 -= ext                     # north edge
            else:
                raise SystemExit(f"template pin shape not on a die edge: {st}")
            line = f"{pre}( {x0} {y0} ) ( {x1} {y1} ){mid}( {px} {py} ) N{post}\n"
            n += 1
        out.append(line)
    if not n:
        raise SystemExit("template has no pin shapes to extend")
    return "".join(out)


def frame_template(fr: dict, src: str) -> str:
    """The template the wrapper reads: upstream's, with the frame's
    template_power_pins marked and its template_pin_extend_um applied."""
    if fr.get("template_power_pins"):
        src = mark_power_pins(src, fr["template_power_pins"])
    if fr.get("template_pin_extend_um"):
        src = extend_template_pins(src, fr["die_um"], fr["template_pin_extend_um"])
    return src


def fetch_upstream(world: dict, t: dict):
    c = t["carrier"]
    fr = world["frames"][c["frame"]]
    d = TARGETS / ".upstream" / c["frame"]
    if not (d / ".git").exists():
        d.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", "clone", "-q", "--filter=blob:none", fr["repo"], str(d)], check=True)
    subprocess.run(["git", "-C", str(d), "checkout", "-q", fr["commit"]], check=True)
    if fr.get("template_power_pins") or fr.get("template_pin_extend_um"):
        src = (d / fr["def_template"]).read_text()
        (TARGETS / ".upstream" / template_def_name(c["frame"], fr)).write_text(
            frame_template(fr, src))


def print_failed_step(run: Path, lines: int = 120):
    """The end of the last step's own logs, so a failure can be read from the
    CI log alone (the run directory is only in the uploaded artifact)."""
    steps = sorted((d for d in run.glob("[0-9]*-*") if d.is_dir()),
                   key=lambda d: int(d.name.split("-", 1)[0]))
    if not steps:
        return
    last = steps[-1]
    for log in sorted(last.rglob("*.log")):
        text = log.read_text(errors="replace").splitlines()
        print(f"--- last {min(lines, len(text))} lines of {log.relative_to(ROOT)} ---")
        print("\n".join(text[-lines:]))


def print_failed_reports(run: Path, metrics: dict, lines: int = 80):
    """Excerpts of the reports behind failing G1, G3 and G4 rows (DRC, LVS,
    STA checks), for the same reason as print_failed_step: CI keeps only the
    log readable."""
    picks = [("magic__drc_error__count", "*-magic-drc/reports/*.rpt",
              re.compile(r"^[^\d\s-]")),   # rule names, not the coordinates
             ("antenna__violating__nets", "*-openroad-checkantennas*/reports/antenna_summary.rpt", None),
             ("design__lvs_error__count", "*-netgen-lvs/reports/lvs.netgen.rpt",
              re.compile(r"no matching|[Mm]ismatch|disconnected|do not match|failed|^Net: ")),
             ]
    # G4 and G1: the violators and the worst setup path of the corner with
    # the most violations (LibreLane STAPostPNR's per-corner reports)
    def corners(prefix):
        return {k.split("corner:")[1]: v for k, v in metrics.items()
                if k.startswith(prefix + "__corner:") and isinstance(v, (int, float))}
    elec = {}
    for kind in ("slew", "cap", "fanout"):
        for cn, v in corners(f"design__max_{kind}_violation__count").items():
            elec[cn] = elec.get(cn, 0) + v
    sta = sorted(run.glob("*-openroad-stapostpnr"))
    if sta and elec and max(elec.values()) > 0:
        cn = max(elec, key=elec.get)
        rpt = sta[-1] / cn / "checks.rpt"
        if rpt.exists():
            text = rpt.read_text(errors="replace").split("report_check_types", 1)[-1].splitlines()
            print(f"--- {elec[cn]} slew/cap/fanout violations at {cn}: first {min(lines, len(text))} lines of report_check_types in {rpt.relative_to(ROOT)} ---")
            print("\n".join(text[:lines]))
    setup = corners("timing__setup__ws")
    if sta and setup and min(setup.values()) < 0:
        cn = min(setup, key=setup.get)
        rpt = sta[-1] / cn / "max.rpt"
        if rpt.exists():
            text = rpt.read_text(errors="replace").splitlines()
            print(f"--- setup {setup[cn]:+.3f} ns at {cn}: first {min(2 * lines, len(text))} lines of {rpt.relative_to(ROOT)} ---")
            print("\n".join(text[:2 * lines]))
    for key, pattern, keep in picks:
        if not metrics.get(key):
            continue
        for rpt in sorted(run.glob(pattern)):
            text = rpt.read_text(errors="replace").splitlines()
            if keep is not None:
                text = [ln for ln in text if keep.search(ln)]
            print(f"--- {key} = {metrics[key]}: first {min(lines, len(text))} lines of {rpt.relative_to(ROOT)} ---")
            print("\n".join(text[:lines]))
    # G4: how the slew counts developed, step by step: the mid-flow STA runs
    # on estimated wires, the signoff one on extracted wires. A count that is
    # 0 before routing and large at signoff means the estimate was too low.
    if any(v for k, v in metrics.items() if k.startswith("design__max_slew_violation__count__corner:")):
        for sd in sorted(run.glob("*-openroad-sta*"), key=lambda p: int(p.name.split("-")[0]) if p.name.split("-")[0].isdigit() else 0):
            so = sd / "state_out.json"
            if not so.exists():
                continue
            try:
                m = json.loads(so.read_text()).get("metrics", {})
            except ValueError:
                continue
            row = {k.split("corner:", 1)[1]: v for k, v in m.items()
                   if k.startswith("design__max_slew_violation__count__corner:")}
            if row:
                print(f"--- max slew violations after {sd.name}: " +
                      ", ".join(f"{c} {row[c]}" for c in sorted(row)))
    # G4: the violators behind a failing slew / capacitance / fanout row, from
    # the signoff STA's checks.rpt at the corner with the most of them
    for kind in ("slew", "cap", "fanout"):
        per = {k.split("corner:", 1)[1]: v for k, v in metrics.items()
               if k.startswith(f"design__max_{kind}_violation__count__corner:") and v}
        if not per:
            continue
        corner = max(per, key=lambda c: per[c])
        for rpt in sorted(run.glob(f"*-openroad-stapostpnr/{corner}/checks.rpt"))[-1:]:
            text = rpt.read_text(errors="replace").splitlines()
            title = {"slew": "max slew", "cap": "max capacitance", "fanout": "max fanout"}[kind]
            start = next((i for i, ln in enumerate(text) if ln.strip().lower().startswith(title)), None)
            if start is None:
                continue
            sect = []
            for ln in text[start:]:
                if sect and re.match(r"^\s*max (slew|capacitance|fanout)\b", ln, re.I) and ln.strip().lower() != title:
                    break
                sect.append(ln)
            masters = run_cell_masters(run)
            out = []
            for ln in sect[:lines]:
                m = re.match(r"\s*(\S+)/(\w+)\s+-?[\d.]+", ln)
                if m and m.group(1) in masters:
                    ln += f"   [{masters[m.group(1)]}]"
                out.append(ln)
            print(f"--- max {kind} violators at {corner} ({per[corner]}): first {min(lines, len(sect))} lines of {rpt.relative_to(ROOT)} ---")
            print("\n".join(out))


def run_cell_masters(run: Path) -> dict:
    """{instance: cell} from a run's final netlist, to name each violator's cell."""
    out = {}
    for nl in sorted((run / "final" / "nl").glob("*.nl.v"))[:1]:
        for m in re.finditer(r"^\s*([A-Za-z_]\w*)\s+(\\\S+|[A-Za-z_][\w$]*)\s*\(", nl.read_text(errors="replace"), re.M):
            if m.group(1) not in ("module", "input", "output", "wire", "assign", "inout"):
                out[m.group(2).lstrip("\\")] = m.group(1)
    return out


def harden(world: dict, t: dict, extra: list[str]) -> int:
    stages = []
    if t["kind"] == "macro":
        stages = [("core", f"targets/{t['_stem']}/config.json")]
    elif t["kind"] == "carrier":
        fetch_upstream(world, t)
        stages = [("core", f"targets/{t['_stem']}/core.json"), ("wrapper", f"targets/{t['_stem']}/wrapper.json")]
    else:
        print("the Tiny Tapeout target hardens in .github/workflows/gds.yaml")
        return 1
    ok_all = True
    verdicts = {}
    for stage, cfg in stages:
        cmd = ["librelane", "--docker-no-tty", "--dockerized", "--pdk", t["pdk"],
               "--run-tag", stage, "--overwrite", cfg] + extra
        print("$ " + " ".join(cmd), flush=True)
        r = subprocess.run(cmd, cwd=ROOT)
        mp = ROOT / "targets" / t["_stem"] / "runs" / stage / "final" / "metrics.json"
        if not mp.exists():
            print(f"{stage}: LibreLane exited {r.returncode} and wrote no final/metrics.json")
            print_failed_step(ROOT / "targets" / t["_stem"] / "runs" / stage)
            verdicts[stage] = f"FAIL (LibreLane exit {r.returncode}, no metrics)"
            ok_all = False
            break
        metrics = json.loads(mp.read_text())
        print(f"--- {stage} final/metrics.json ---")
        print(json.dumps(metrics, indent=1, sort_keys=True))
        print(f"--- {stage} signoff gates ---")
        ok = print_gates(gates(world, t, metrics, stage))
        print_failed_reports(ROOT / "targets" / t["_stem"] / "runs" / stage, metrics)
        verdicts[stage] = "PASS" if ok else "FAIL"
        ok_all &= ok and r.returncode == 0
        # G7: the routed netlist (final/nl, fill and tap cells included)
        # runs the lockstep bench on the PDK's cell models. The wrapper stage
        # adds only wiring, so the core's netlist carries the logic.
        if stage == "core":
            nl = ROOT / "targets" / t["_stem"] / "runs" / stage / "final" / "nl"
            top, _ = synth_top(world, t)
            pdk_root = Path(os.environ.get("PDK_ROOT", Path.home() / ".ciel"))
            g = run_glsim(world, t, pdk_root, nl / f"{top}.nl.v", xtrace=True) if (nl / f"{top}.nl.v").exists() else 2
            print(f"G7    gate-level lockstep on final/nl/{top}.nl.v ({t['pdk']} cell models): {'PASS' if g == 0 else 'FAIL'}")
            if g == 0 and t.get("lockstep", {}).get("harden_mutants"):
                # the target asks for its netlist mutants on the routed
                # netlist too: G7 holds only if every one is caught
                ok_m = gl_mutant_suite(world, t, pdk_root, nl / f"{top}.nl.v")
                print(f"G7    netlist mutants and variants on final/nl/{top}.nl.v: {'PASS' if ok_m else 'FAIL'}")
                g = 0 if ok_m else 1
            verdicts[stage] += f", G7 {'PASS' if g == 0 else 'FAIL'}"
            ok_all &= g == 0
    print("verdict: " + ", ".join(f"{k} {v}" for k, v in verdicts.items()))
    return 0 if ok_all else 1


# --------------------------------------------------------------------------
# main
# --------------------------------------------------------------------------

def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list")
    sub.add_parser("check")
    sub.add_parser("generate")
    sub.add_parser("mutants")
    sub.add_parser("rtl-mutants")
    sub.add_parser("report")
    sub.add_parser("refresh-frames")
    for c in ("synth", "sta"):
        p = sub.add_parser(c)
        p.add_argument("target")
        p.add_argument("--pdk-root", default=os.environ.get("PDK_ROOT"))
        p.add_argument("--pdk-label", default="")
        p.add_argument("--no-save", action="store_true")
    p = sub.add_parser("glsim")
    p.add_argument("target")
    p.add_argument("--pdk-root", default=os.environ.get("PDK_ROOT"))
    p.add_argument("--netlist", default="")
    p.add_argument("--mutants", action="store_true",
                   help="also break the netlist each way in GL_MUTANTS (each must fail) and "
                        "vary it each way in GL_SAME (each must pass)")
    p.add_argument("--xtrace", action="store_true",
                   help="on a mismatch, trace the first X output back through the netlist")
    p = sub.add_parser("signoff")
    p.add_argument("target")
    p.add_argument("metrics")
    p.add_argument("--stage", default="core", choices=["core", "wrapper"])
    p = sub.add_parser("harden")
    p.add_argument("target")
    p.add_argument("extra", nargs="*")
    a = ap.parse_args(argv)
    world = load_world()

    if a.cmd == "list":
        for n, t in world["targets"].items():
            print(f"{n:<18} {t['kind']:<12} {t['pdk']:<10} {t['summary']}")
        return 0
    if a.cmd == "check":
        errs = check(world)
        for x in errs:
            print("FAIL  " + x)
        n = len(world["targets"])
        print(f"tapeout check: {n} targets, rules T1-T13, {len(errs)} problems")
        return 1 if errs else 0
    if a.cmd in ("generate", "report"):
        for rel, text in generated_files(world).items():
            p = ROOT / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            if not p.exists() or p.read_text() != text:
                p.write_text(text)
                print(f"wrote {rel}")
        return 0
    if a.cmd == "mutants":
        return mutants(world)
    if a.cmd == "rtl-mutants":
        return rtl_mutants(world)
    if a.cmd == "refresh-frames":
        return refresh_frames(world)
    t = world["targets"].get(getattr(a, "target", ""))
    if t is None:
        print(f"unknown target; known: {', '.join(world['targets'])}")
        return 2
    if a.cmd in ("synth", "sta"):
        if t["kind"] == "tinytapeout":
            print("the Tiny Tapeout target is measured by syn/area_sky130.sh and the gds workflow")
            return 2
        if not a.pdk_root:
            print("pass --pdk-root (the directory holding sky130A/ or gf180mcuD/)")
            return 2
        root = Path(a.pdk_root)
        res_p = RESULTS / f"{t['_stem']}.json"
        res = json.loads(res_p.read_text()) if res_p.exists() else {}
        if a.cmd == "synth":
            res["synth"] = run_synth(world, t, root, a.pdk_label or str(root))
            res.pop("sta", None)   # a new netlist makes old timing stale
            print(json.dumps(res["synth"], indent=1))
        else:
            res["sta"] = run_sta(world, t, root)
            print(json.dumps(res["sta"], indent=1))
        if not a.no_save:
            RESULTS.mkdir(exist_ok=True)
            res_p.write_text(json.dumps(res, indent=1) + "\n")
        return 0
    if a.cmd == "glsim":
        if t["kind"] == "tinytapeout":
            print("the Tiny Tapeout target runs gate level in gds.yaml (gl_test)")
            return 2
        if not a.pdk_root:
            print("pass --pdk-root (the directory holding the PDK)")
            return 2
        nl = Path(a.netlist) if a.netlist else gl_netlist_default(t)
        rc = run_glsim(world, t, Path(a.pdk_root), nl, xtrace=a.xtrace)
        print(f"glsim {t['_stem']} on {nl.name}: {'PASS' if rc == 0 else 'FAIL'}")
        if rc or not a.mutants:
            return rc
        return 0 if gl_mutant_suite(world, t, Path(a.pdk_root), nl) else 1
    if a.cmd == "signoff":
        metrics = json.loads(Path(a.metrics).read_text())
        return 0 if print_gates(gates(world, t, metrics, a.stage)) else 1
    if a.cmd == "harden":
        return harden(world, t, a.extra)
    return 2


if __name__ == "__main__":
    sys.exit(main())
