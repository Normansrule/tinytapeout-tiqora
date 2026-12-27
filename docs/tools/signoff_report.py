#!/usr/bin/env python3
"""Turn a saved log of the Tiny Tapeout `gds` job into a Markdown timing report.

Usage:
    gh api repos/OWNER/REPO/actions/jobs/JOB/logs > gds.log
    python3 docs/tools/signoff_report.py gds.log --run RUN --repo OWNER/REPO \
        --branch BRANCH --commit SHA --date YYYY-MM-DD > docs/signoff/FILE.md

Everything in the report is copied from the log: the LibreLane metrics line,
the signoff audit verdicts (syn/signoff_audit.py, G1 to G7) and the worst
setup path at the slowest corner as OpenSTA printed it. The only derived
number is the clock-period estimate (period minus worst setup slack), which
the report labels as an estimate. Deterministic: the same log gives the same
bytes. Fails (exit 1) if any of the three parts is missing from the log.
"""
import argparse
import json
import re
import sys

TS = re.compile(r"^\d{4}-\d\d-\d\dT[\d:.]+Z ?")
CORNERS = [f"{a}_{b}" for a in ("max", "nom", "min")
           for b in ("ss_100C_1v60", "tt_025C_1v80", "ff_n40C_1v95")]


def lines_of(path):
    with open(path, encoding="utf-8", errors="replace") as f:
        return [TS.sub("", l.rstrip("\n")) for l in f]


def metrics(lines):
    for l in reversed(lines):
        s = l.strip()
        if s.startswith("{") and '"timing__setup__ws"' in s:
            return json.loads(s)
    sys.exit("signoff_report: no LibreLane metrics line in the log")


def audit(lines):
    got = [l.strip() for l in lines if re.match(r"\s*(PASS|FAIL) G\d ", l)]
    if not got:
        sys.exit("signoff_report: no signoff audit verdicts (G1..G7) in the log")
    return got


def worst_path(lines, corner="max_ss_100C_1v60"):
    heads = (f"##[group]{corner}: in full, the worst path",
             f"##[group]{corner}: the worst path in full")
    out, on = [], False
    for l in lines:
        if l.startswith(heads):
            on = True
            continue
        if on:
            if l.startswith("##[endgroup]") or l.startswith("##[group]"):
                break
            out.append(l)
            if "slack (" in l:
                break
    # keep only the first path
    if not out or not any("slack (" in l for l in out):
        sys.exit(f"signoff_report: no full worst path for {corner} in the log")
    return out


def f3(x):
    return f"{x:+.3f}"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("log")
    ap.add_argument("--run", required=True)
    ap.add_argument("--repo", required=True)
    ap.add_argument("--branch", required=True)
    ap.add_argument("--commit", required=True)
    ap.add_argument("--date", required=True)
    ap.add_argument("--top", required=True)
    ap.add_argument("--period", type=float, default=20.0)
    a = ap.parse_args()

    L = lines_of(a.log)
    m, g, p = metrics(L), audit(L), worst_path(L)
    run_url = f"https://github.com/{a.repo}/actions/runs/{a.run}"
    ws = m["timing__setup__ws"]
    o = []
    w = o.append
    w(f"# Signoff timing report: `{a.top}`, GitHub run {a.run}")
    w("")
    w(f"Measured by the `gds` workflow ([run {a.run}]({run_url})) on branch "
      f"`{a.branch}`, commit `{a.commit[:7]}`, {a.date}. Copied from that job's log by "
      f"`python3 docs/tools/signoff_report.py`; nothing here is typed by hand. "
      f"Clock constraint: {a.period:g} ns ({1000 / a.period:g} MHz).")
    w("")
    w("## Signoff audit (`syn/signoff_audit.py`)")
    w("")
    for l in g:
        w(f"- {l}")
    w("")
    w("## Setup and hold slack per corner (OpenSTA, after routing)")
    w("")
    w("| Corner | Setup slack (ns) | Setup violations | Hold slack (ns) | Hold violations | Slew / cap / fanout violations |")
    w("|---|---:|---:|---:|---:|---:|")
    for c in CORNERS:
        k = f"__corner:{c}"
        w(f"| {c} | {f3(m['timing__setup__ws' + k])} | {m['timing__setup_vio__count' + k]} "
          f"| {f3(m['timing__hold__ws' + k])} | {m['timing__hold_vio__count' + k]} "
          f"| {m['design__max_slew_violation__count' + k]} / {m['design__max_cap_violation__count' + k]}"
          f" / {m['design__max_fanout_violation__count' + k]} |")
    w("")
    need = a.period - ws
    w(f"Worst setup slack {f3(ws)} ns. The slowest path therefore needs about "
      f"{need:.2f} ns, about {1000 / need:.0f} MHz at that corner "
      f"(**estimate** from the slack; the Tiny Tapeout pads, not this logic, set the "
      f"chip's real clock limit).")
    w("")
    w("## Physical checks")
    w("")
    w("| Check | Result |")
    w("|---|---:|")
    rows = [
        ("Routing DRC errors", m["route__drc_errors"]),
        ("Magic DRC errors", m["magic__drc_error__count"]),
        ("LVS errors", m["design__lvs_error__count"]),
        ("Antenna violations (nets)", m["antenna__violating__nets"]),
        ("Power-grid violations", m["design__power_grid_violation__count"]),
        ("Inferred latches", m["design__inferred_latch__count"]),
        ("Die area (µm²)", f"{m['design__die__area']:,}"),
        ("Core utilisation", f"{100 * m['design__instance__utilization']:.1f}%"),
        ("Standard cells (excluding fill and tap)",
         f"{m['design__instance__count'] - m['design__instance__count__class:fill_cell'] - m['design__instance__count__class:tap_cell']:,}"),
        ("Flip-flops", f"{m['design__instance__count__class:sequential_cell']:,}"),
    ]
    for k, v in rows:
        w(f"| {k} | {v} |")
    w("")
    w("## Worst setup path at max_ss_100C_1v60, as OpenSTA printed it")
    w("")
    w("```")
    o.extend(p)
    w("```")
    sys.stdout.write("\n".join(o) + "\n")


if __name__ == "__main__":
    main()
