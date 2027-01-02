#!/usr/bin/env python3
"""coverage.py — how much of the RTL the self-checking benches exercise.

Shared, byte-identical in tiqora-skywater130 and tinytapeout-tiqora.

Each bench named on the command line (a `make` target in test/) is rebuilt
with Verilator's line and toggle coverage, from the same file list and
plusargs its iverilog build uses (read from `make -n <target>`), and run
again. The counters are merged and reported per source file under src/:

  line    every statement, branch arm and case item that ran at least once,
          in any instance of the module in any bench
  toggle  every bit of every signal that went both 0->1 and 1->0

Usage (from test/, after `make sim` has written the programs the benches
load):
  python3 coverage.py [--min-line PCT] [--min-toggle PCT] TARGET...
  python3 coverage.py --uncovered FILE TARGET...   also list unrun lines

It prints the table and the totals, writes coverage_report.txt, and exits 1
if a bench fails or a total is under its floor. The floors are set from a
measured run (the Makefile's `coverage` target), so a change that stops a
bench reaching code fails it; they are not targets to tune down.
"""
from __future__ import annotations

import argparse
import collections
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
MAIN = r"""
#include <cstdlib>
#include <memory>
#include "verilated.h"
#include "verilated_cov.h"
#include "%(top)s.h"
int main(int argc, char** argv) {
    const std::unique_ptr<VerilatedContext> ctx{new VerilatedContext};
    ctx->commandArgs(argc, argv);
    const std::unique_ptr<%(top)s> top{new %(top)s{ctx.get()}};
    while (!ctx->gotFinish()) {
        top->eval();
        if (!top->eventsPending()) break;
        ctx->time(top->nextTimeSlot());
    }
    top->final();
    ctx->coveragep()->write(std::getenv("COV_FILE"));
    return ctx->gotFinish() ? 0 : 1;
}
"""


def bench_commands(target: str):
    """[(top, files, defines, vvp, [(self_checked, plusargs)])] from `make -n target`."""
    out = subprocess.run(["make", "-s", "-n", target], cwd=HERE, capture_output=True, text=True, errors="replace")
    if out.returncode:
        raise SystemExit(f"make -n {target} failed:\n{out.stderr}")
    builds, runs = {}, collections.defaultdict(list)
    for line in out.stdout.splitlines():
        line = line.split(">")[0].split("||")[0].strip()
        try:
            words = shlex.split(line) if line else []
        except ValueError:                # a shell line we do not need (e.g. a trailing \)
            words = line.split()
        if "$(" in line and ("vvp" in words or "vv.sh" in words):
            # a plusarg built by the shell, e.g. +ECALL=$(python3 ...): let
            # the shell expand the words as make would run them
            words = subprocess.run(["sh", "-c", f'for a in {line}; do printf "%s\\n" "$a"; done'],
                                   cwd=HERE, capture_output=True, text=True).stdout.splitlines()
        if ("iverilog" in line or "iv.sh" in words) and "-s" in words and "-o" in words:
            vvp = words[words.index("-o") + 1]
            top = words[words.index("-s") + 1]
            files = [w for w in words[words.index("-s") + 2:] if w.endswith((".sv", ".v", ".svh"))]
            defs = [w for w in words if w.startswith("-D")]
            builds[vvp] = (top, files, defs)
        for i, w in enumerate(words):
            if w.endswith(".vvp") and i > 0 and words[i - 1] in ("vvp", "-n", "vv.sh"):
                runs[w].append((words[i - 1] == "vv.sh", [x for x in words[i + 1:] if x.startswith("+")]))
    res = []
    for vvp, (top, files, defs) in builds.items():
        res.append((top, files, defs, vvp, runs.get(vvp) or [(True, [])]))
    return res


def deep_defparams(files, work: Path, tag: str):
    """Verilator takes no defparam with more than one dot. For each such
    `defparam a.b.c.P = V;` in a bench, drop the line from a copy of the bench
    and give P the value V in a copy of the source that declares it. Both
    copies start with a `line directive, so coverage still counts against the
    original file and line numbers."""
    rx = re.compile(r"^\s*defparam\s+\w+(?:\.\w+){2,}\.(\w+)\s*=\s*(\w+)\s*;", re.M)
    out, sets = list(files), {}
    for i, f in enumerate(files):
        text = (HERE / f).read_text()
        found = rx.findall(text)
        if not found:
            continue
        for name, val in found:
            if not val.isdigit():
                m = re.search(r"localparam\s+(?:int\s+)?%s\s*=\s*(\d+)" % val, text)
                if not m:
                    raise SystemExit(f"{f}: cannot resolve defparam value {val}")
                val = m.group(1)
            sets[name] = val
        cp = work / f"{tag}_{Path(f).name}"
        cp.write_text(f'`line 1 "{f}" 0\n' + rx.sub("", text))
        out[i] = str(cp)
    for name, val in sets.items():
        prx = re.compile(r"(parameter\b[^;=]*\b%s\s*=\s*)([^,;)\n]+)" % name)
        hits = [i for i, f in enumerate(out) if prx.search(Path(HERE / f).read_text())]
        if len(hits) != 1:
            raise SystemExit(f"defparam {name}: {len(hits)} source files declare it")
        f = out[hits[0]]
        cp = work / f"{tag}_{Path(f).name}"
        cp.write_text(f'`line 1 "{f}" 0\n' + prx.sub(lambda m: m.group(1) + val, (HERE / f).read_text(), count=1))
        out[hits[0]] = str(cp)
    return out


def comparable(text: str) -> list[str]:
    """A bench's printed lines without each simulator's own notices."""
    skip = re.compile(r"\$finish|^-Info|^VCD info|readmemh|\$dumpvar|^\s*$")
    return [l.rstrip() for l in text.splitlines() if not skip.search(l)]


def build_and_run(target: str, work: Path, log) -> list[Path]:
    dats = []
    for n, (top, files, defs, vvp, runs) in enumerate(bench_commands(target)):
        obj = work / f"{target}_{n}"
        files = deep_defparams(files, work, f"{target}_{n}")
        (work / f"{target}_{n}_main.cpp").write_text(MAIN % {"top": "V" + top})
        cmd = ["verilator", "--cc", "--exe", "--build", "--timing", "-j", str(os.cpu_count() or 2),
               "--coverage-line", "--coverage-toggle", "-Wno-fatal", "-Wno-lint", "-Wno-style",
               "-Wno-TIMESCALEMOD", "--top-module", top, "-Mdir", str(obj), "-o", "V" + top,
               *defs, *files, str(work / f"{target}_{n}_main.cpp")]
        r = subprocess.run(cmd, cwd=HERE, capture_output=True, text=True, errors="replace")
        log.write(f"$ {' '.join(cmd)}\n{r.stdout[-2000:]}{r.stderr[-4000:]}\n")
        if r.returncode:
            raise SystemExit(f"{target}: Verilator build of {top} failed (see coverage_build.log)")
        for k, (checked, plus) in enumerate(runs):
            dat = work / f"{target}_{n}_{k}.dat"
            env = dict(os.environ, COV_FILE=str(dat))
            r = subprocess.run([str(obj / ("V" + top)), *plus], cwd=HERE, env=env,
                               capture_output=True, text=True, errors="replace")
            text = r.stdout + r.stderr
            log.write(f"$ V{top} {' '.join(plus)}\n{text[-3000:]}\n")
            bad = r.returncode or re.search(r"^ *FAIL( |$)|FAILED", text, re.M)
            if checked:
                # vv.sh's verdict: no FAIL line and a PASSED line
                bad = bad or not re.search(r"PASSED *$", text, re.M)
            else:
                # make judges this bench's output with its own script, so the
                # Verilator run must print what the Icarus run prints
                iv = subprocess.run(["vvp", "-n", vvp, *plus], cwd=HERE, capture_output=True,
                                    text=True, errors="replace")
                a_, b_ = comparable(iv.stdout + iv.stderr), comparable(text)
                if a_ != b_:
                    diff = next((f"icarus: {x!r}\nverilator: {y!r}" for x, y in zip(a_, b_) if x != y),
                                f"{len(a_)} lines against {len(b_)}")
                    raise SystemExit(f"{target}: {top} {' '.join(plus)} printed differently under Verilator:\n{diff}")
            if bad:
                raise SystemExit(f"{target}: {top} {' '.join(plus)} did not pass under Verilator:\n{text[-1500:]}")
            dats.append(dat)
            print(f"  {target:<10} {top:<14} {' '.join(plus)[:50]:<50} ran", flush=True)
    return dats


def parse_dat(paths):
    """{file: {'line': {lineno: hits}, 'toggle': {point: hits}}} merged over runs."""
    cov = collections.defaultdict(lambda: {"line": collections.Counter(), "toggle": collections.Counter()})
    rx = re.compile(r"^C '(.*)' (\d+)$")
    for p in paths:
        for line in p.read_text(errors="replace").splitlines():
            m = rx.match(line)
            if not m:
                continue
            fields = dict(kv.split("\x02", 1) for kv in m.group(1).split("\x01")[1:] if "\x02" in kv)
            f = fields.get("f", "")
            if "/src/" not in os.path.abspath(os.path.join(HERE, f)) and not f.startswith("../src/"):
                continue
            kind = "toggle" if fields.get("page", "").startswith("v_toggle") else "line"
            # one point per place in the source, merged over every instance
            # and bench: a line counts as run if any copy of it ran
            key = (fields.get("l", "0"), fields.get("n", ""), fields.get("o", ""),
                   fields.get("page", "").split("/", 1)[0])
            cov[os.path.normpath(f)][kind][key] += int(m.group(2))
    return cov


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("targets", nargs="+")
    ap.add_argument("--min-line", type=float, default=0.0)
    ap.add_argument("--min-toggle", type=float, default=0.0)
    ap.add_argument("--uncovered", action="append", default=[],
                    help="list the line points under src/ in this file that never ran")
    a = ap.parse_args(argv)
    if not shutil.which("verilator"):
        print("coverage.py needs verilator")
        return 2
    work = Path(tempfile.mkdtemp(prefix="cov_", dir=HERE))
    dats = []
    with open(HERE / "coverage_build.log", "w") as log:
        try:
            for t in a.targets:
                dats += build_and_run(t, work, log)
        except SystemExit as ex:
            print(ex)
            shutil.rmtree(work, ignore_errors=True)
            return 1
    cov = parse_dat(dats)
    shutil.rmtree(work, ignore_errors=True)
    rows, tl, tlh, tt, tth = [], 0, 0, 0, 0
    for f in sorted(cov):
        L, T = cov[f]["line"], cov[f]["toggle"]
        lh, th = sum(1 for v in L.values() if v), sum(1 for v in T.values() if v)
        tl, tlh, tt, tth = tl + len(L), tlh + lh, tt + len(T), tth + th
        rows.append(f"{f.replace('../src/', 'src/'):<40} line {lh:5}/{len(L):<5} {100*lh/max(len(L),1):5.1f}%   "
                    f"toggle {th:6}/{len(T):<6} {100*th/max(len(T),1):5.1f}%")
    lp, tp = 100 * tlh / max(tl, 1), 100 * tth / max(tt, 1)
    rows.append(f"{'TOTAL':<40} line {tlh:5}/{tl:<5} {lp:5.1f}%   toggle {tth:6}/{tt:<6} {tp:5.1f}%")
    vver = subprocess.run(['verilator', '--version'], capture_output=True, text=True, errors="replace").stdout.split()[1]
    rows.append(f"benches: {' '.join(a.targets)} (Verilator {vver})")
    for uf in a.uncovered:
        key = os.path.normpath(uf if uf.startswith("..") else "../" + uf)
        # a branch point names its arm: [else] on an `if` line is the arm
        # that was never taken
        miss = sorted({(int(k[0]), k[2]) for k, v in cov.get(key, {"line": {}})["line"].items() if not v})
        src = (HERE / key).read_text().splitlines() if (HERE / key).exists() else []
        rows.append(f"\nnever run in {uf}:")
        rows += [f"  {n:5} {'[' + o + ']':<8} {src[n-1].strip()[:90] if n <= len(src) else ''}" for n, o in miss]
    text = "\n".join(rows) + "\n"
    (HERE / "coverage_report.txt").write_text(text)
    print(text, end="")
    ok = tl > 0 and tt > 0 and lp >= a.min_line and tp >= a.min_toggle
    print(f"coverage: line {lp:.1f}% (floor {a.min_line}), toggle {tp:.1f}% (floor {a.min_toggle}): "
          + ("PASSED" if ok else "FAILED"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
