#!/usr/bin/env python3
"""vplan.py — the verification plan: every feature of the chip against every way it is checked.

    python3 docs/tools/vplan.py            write docs/VPLAN.md
    python3 docs/tools/vplan.py --check    fail if VPLAN.md is stale or the plan breaks a rule (make docs)
    python3 docs/tools/vplan.py --mutants  break the plan or a source in a scratch copy; --check must fail

Shared unchanged by tiqora-skywater130 and tinytapeout-tiqora. docs/vplan.json lists the
features (rows) and the methods (columns: simulation, formal, gate level, FPGA, bring-up);
each cell names the checks that cover that feature by that method. Nothing in a cell is
taken on trust; every name is looked up where it lives:

    kind "make"    a target of the method's Makefile; with "within", also one of that
                   target's prerequisites (so `make sim` really runs it); with "cocotb",
                   also cocotb:<test> for a test of that file, which `make` runs at RTL
    kind "formal"  a module that syn/formal/run.sh proves, equiv:<name> for a
                   syn/<name>_equiv.ys that the test Makefile's equiv target runs, or
                   py:<name> for a sw/<name>_proof.py that its formal target runs
    kind "cocotb"  a cocotb test in test/test.py that is NOT skipped at gate level
    kind "rung"    a rung of the bring-up ladder, read from its source file

and the plan must be complete both ways: a cell with no check names its gap and why, and
every check of a method (each prerequisite of `make sim`, each gate-level test, each proof,
each rung) belongs to a feature, or to the plan's "infrastructure" list with a reason.

Mutant counts come from the mutation scripts (docs/vplan.json "mutants"): a pattern per
file whose first group is the check a mutant targets; a cell shows how many deliberate
breaks its checks are known to catch. Prose holds no number: the counts are computed.
"""
import glob, json, os, re, shutil, subprocess, sys, tempfile

CFG = "docs/vplan.json"
OUT = "docs/VPLAN.md"
HERE = os.path.dirname(os.path.abspath(__file__))
DIGIT = re.compile(r"(?<![\w.])\d")
NAMES = ("RV32E", "W25Q128", "Basys 3", "2^32")


def read(root, path):
    with open(os.path.join(root, path), encoding="utf-8") as f:
        return f.read()


def has_number(text):
    for n in NAMES:
        text = text.replace(n, "")
    return bool(DIGIT.search(text))


def make_targets(root, makefile):
    txt = read(root, makefile)
    targets = set(re.findall(r"^([A-Za-z0-9_.-]+):(?!=)", txt, re.M))
    deps = {}
    for t, d in re.findall(r"^([A-Za-z0-9_.-]+):(?!=)([^\n]*)", txt, re.M):
        deps[t] = d.split()
    return targets, deps


class Plan:
    """docs/vplan.json, resolved against the repository. .problems lists every broken rule."""

    def __init__(self, root):
        self.root = root
        self.cfg = json.loads(read(root, CFG))
        self.problems = []
        self.universe = {}      # method key -> every check that method has
        self.valid = {}         # method key -> function(id) -> problem text or None
        for m in self.cfg["methods"]:
            getattr(self, "_m_" + m["kind"])(m)
        self.counts = self._mutant_counts()
        self._check()

    # ---- what each kind of method offers
    def _m_make(self, m):
        targets, deps = make_targets(self.root, m["makefile"])
        within = set(deps.get(m["within"], [])) if m.get("within") else None
        if m.get("within") and m["within"] not in targets:
            self.problems.append(f"{m['key']}: no target '{m['within']}' in {m['makefile']}")
        tests = set()
        if m.get("cocotb"):     # the cocotb tests `make` runs at RTL count here too, as cocotb:<test>
            tests = set(re.findall(r"@cocotb\.test\([^)]*\)[^\n]*\n\s*async def (\w+)", read(self.root, m["cocotb"])))
        self.universe[m["key"]] = (within if within is not None else set()) | {"cocotb:" + t for t in tests}

        def ok(i):
            if i.startswith("cocotb:"):
                return None if i[7:] in tests else f"no cocotb test {i[7:]} in {m['cocotb']}"
            if i not in targets:
                return f"no target '{i}' in {m['makefile']}"
            if within is not None and i not in within:
                return f"'{i}' is not run by `make {m['within']}` ({m['makefile']})"
            return None
        self.valid[m["key"]] = ok

    def _m_formal(self, m):
        run = read(self.root, m["script"])
        # prove (smtbmc), prove_sat (SAT temporal induction), prove_comb (combinational SAT)
        proved = {mod for mod in re.findall(r"^(?:\[[^\]]*\] && )?prove(?:_sat|_comb)? (\w+)", run, re.M)
                  if glob.glob(os.path.join(self.root, "src", "*", mod + ".sv"))}
        # <module>:<props> names one property file of a module that has several; such
        # a module is then claimed file by file (the plain name stays valid too)
        files = {}
        for mod, props in re.findall(r"^(?:\[[^\]]*\] && )?prove(?:_sat|_comb)? (\w+) +syn/formal/(\w+)_props\.svh", run, re.M):
            if mod in proved:
                files.setdefault(mod, set()).add(props)
        split = {f"{mod}:{p}" for mod, ps in files.items() if len(ps) > 1 for p in ps}
        claim = (proved - {mod for mod, ps in files.items() if len(ps) > 1}) | split
        proved |= split
        # the whole-chip reset proof: prove_reset checks the pins listed in reset_pins.txt
        if re.search(r"^(?:\[[^\]]*\] && )?prove_reset\b", run, re.M) and \
                os.path.exists(os.path.join(self.root, "syn/formal/reset_pins.txt")):
            proved.add("reset_pins")
            claim.add("reset_pins")
        mk = read(self.root, m["makefile"])
        eq = re.search(r"^equiv:[^\n]*\n((?:\t[^\n]*\n)+)", mk, re.M)
        equivs = set(re.findall(r"syn/(\w+)_equiv\.ys", eq.group(1))) if eq else set()
        equivs = {e for e in equivs if os.path.exists(os.path.join(self.root, f"syn/{e}_equiv.ys"))}
        # py:<name> for a sw/<name>_proof.py that the Makefile's formal target runs
        fm = re.search(r"^formal:[^\n]*\n((?:\t[^\n]*\n)+)", mk, re.M)
        pys = set(re.findall(r"python3 sw/(\w+)_proof\.py\s*$", fm.group(1), re.M)) if fm else set()
        pys = {p for p in pys if os.path.exists(os.path.join(self.root, f"sw/{p}_proof.py"))}
        self.universe[m["key"]] = claim | {"equiv:" + e for e in equivs} | {"py:" + p for p in pys}

        def ok(i):
            if i.startswith("equiv:"):
                return None if i[6:] in equivs else f"no syn/{i[6:]}_equiv.ys run by `make equiv`"
            if i.startswith("py:"):
                return None if i[3:] in pys else f"no sw/{i[3:]}_proof.py run by `make formal`"
            return None if i in proved else f"{m['script']} proves no module '{i}' in this repository"
        self.valid[m["key"]] = ok

    def _m_cocotb(self, m):
        txt = read(self.root, m["file"])
        tests = re.findall(r"@cocotb\.test\(([^)]*)\)[^\n]*\n\s*async def (\w+)", txt)
        run = {name for args, name in tests if m["skip"] not in args}
        skipped = {name for args, name in tests if m["skip"] in args}
        self.universe[m["key"]] = run

        def ok(i):
            if i in skipped:
                return f"{i} is skipped at gate level ({m['skip']} in {m['file']})"
            return None if i in run else f"no cocotb test {i} in {m['file']}"
        self.valid[m["key"]] = ok

    def _m_rung(self, m):
        mt = re.search(m["pattern"], read(self.root, m["file"]), re.S)
        rungs = set(re.findall(r'"(\w+)"', mt.group(1))) if mt else set()
        if not mt:
            self.problems.append(f"{m['key']}: /{m['pattern']}/ not found in {m['file']}")
        self.universe[m["key"]] = rungs
        self.valid[m["key"]] = lambda i: None if i in rungs else f"no rung '{i}' in {m['file']}"

    # ---- mutation counts per (method, check)
    def _mutant_counts(self):
        counts, self.distinct = {}, set()
        for spec in self.cfg.get("mutants", []):
            path = os.path.join(self.root, spec["file"])
            if not os.path.exists(path):
                self.problems.append(f"mutants: {spec['file']} missing")
                continue
            n = 0
            for no, line in enumerate(open(path, encoding="utf-8")):
                mt = re.search(spec["pattern"], line)
                if mt:
                    key = spec.get("rename", {}).get(mt.group(1), mt.group(1))
                    if spec.get("exists") and not glob.glob(os.path.join(self.root, spec["exists"].format(key))):
                        continue
                    counts[(spec["method"], key)] = counts.get((spec["method"], key), 0) + 1
                    self.distinct.add((spec["file"], no))
                    n += 1
            if n == 0:
                self.problems.append(f"mutants: /{spec['pattern']}/ matches nothing in {spec['file']}")
        return counts

    def mutants_of(self, method, ids):
        return sum(self.counts.get((method, i), 0) for i in ids)

    # ---- the rules
    def _check(self):
        keys = [m["key"] for m in self.cfg["methods"]]
        used = {k: set() for k in keys}
        for f in self.cfg["features"]:
            for k in ("name", "what"):
                if has_number(f.get(k, "")):
                    self.problems.append(f"feature {f['name']!r}: {k} states a number (counts are computed, not typed)")
            for k in list(f.get("cells", {})) + list(f.get("gaps", {})) + list(f.get("na", {})):
                if k not in keys:
                    self.problems.append(f"feature {f['name']!r}: unknown method '{k}'")
            for k in keys:
                ids = f.get("cells", {}).get(k, [])
                gap = f.get("gaps", {}).get(k)
                na = f.get("na", {}).get(k)
                if sum(map(bool, (ids, gap, na))) > 1:
                    self.problems.append(f"feature {f['name']!r}, {k}: more than one of checks, a gap and not applicable")
                if not ids and not gap and not na:
                    self.problems.append(f"feature {f['name']!r}, {k}: empty cell with no gap reason")
                for what, why in (("gap", gap), ("not-applicable", na)):
                    if why and has_number(why):
                        self.problems.append(f"feature {f['name']!r}, {k}: {what} reason states a number")
                for i in ids:
                    why = self.valid[k](i)
                    if why:
                        self.problems.append(f"feature {f['name']!r}, {k}: {why}")
                    used[k].add(i)
        infra = self.cfg.get("infrastructure", {})
        for k, items in infra.items():
            for i, reason in items.items():
                if not reason or has_number(reason):
                    self.problems.append(f"infrastructure {k}/{i}: needs a reason with no number")
                used.setdefault(k, set()).add(i)
        for k in keys:
            for i in sorted(self.universe[k] - used[k]):
                self.problems.append(f"{k}: '{i}' checks something no feature claims (add it to a cell or to infrastructure)")

    # ---- what the deck and the markdown show
    def matrix(self):
        rows = []
        for f in self.cfg["features"]:
            cells = []
            for m in self.cfg["methods"]:
                ids = f.get("cells", {}).get(m["key"], [])
                cells.append({"method": m["key"], "ids": ids, "gap": f.get("gaps", {}).get(m["key"]),
                              "na": None if ids else f.get("na", {}).get(m["key"]),
                              "mutants": self.mutants_of(m["key"], ids)})
            rows.append({"name": f["name"], "what": f.get("what", ""), "hue": f.get("hue", "evidence"), "cells": cells})
        # a cell that does not apply (the feature is not in that build) is out of the count
        n_na = sum(1 for r in rows for c in r["cells"] if c["na"])
        n_cells = sum(len(r["cells"]) for r in rows) - n_na
        covered = sum(1 for r in rows for c in r["cells"] if c["ids"])
        return {"methods": self.cfg["methods"], "rows": rows, "cells": n_cells, "covered": covered, "na": n_na,
                "gaps": n_cells - covered, "mutants": len(self.distinct),
                "checks": sum(len(self.universe[m["key"]]) for m in self.cfg["methods"])}


def markdown(plan):
    mx = plan.matrix()
    c = plan.cfg
    out = ["<!-- generated by docs/tools/vplan.py from docs/vplan.json; edit those, not this file -->",
           f"# {c['title']}", "", c.get("intro", ""), "",
           f"**{mx['covered']} of {mx['cells']}** feature-by-method cells are covered by at least one check; "
           f"**{mx['gaps']}** are named gaps, each with its reason. "
           + (f"**{mx['na']}** more do not apply, each with its reason, and are not counted. " if mx["na"] else "") +
           f"The mutation scripts break the design **{mx['mutants']}** ways on purpose; "
           "the number in a cell counts the breaks its checks are known to catch.", "",
           "| feature | " + " | ".join(m["name"] for m in mx["methods"]) + " |",
           "|---|" + "---|" * len(mx["methods"])]
    for r in mx["rows"]:
        cells = []
        for cell in r["cells"]:
            if cell["ids"]:
                t = ", ".join(f"`{i}`" for i in cell["ids"])
                if cell["mutants"]:
                    t += f" · {cell['mutants']} mutants"
            elif cell["na"]:
                t = f"n/a: {cell['na']}"
            else:
                t = f"gap: {cell['gap']}"
            cells.append(t)
        out.append(f"| **{r['name']}**<br>{r['what']} | " + " | ".join(cells) + " |")
    out += ["", "## How each column is checked", ""]
    for m in mx["methods"]:
        out.append(f"- **{m['name']}** (`{m['run']}`): {m['how']}")
    infra = c.get("infrastructure", {})
    if infra:
        out += ["", "## Checks that guard the project rather than one feature", ""]
        for k, items in infra.items():
            for i, reason in items.items():
                out.append(f"- `{i}` ({k}): {reason}")
    out += ["", "Run `python3 docs/tools/vplan.py --check` to re-check every name above against the "
            "Makefiles, the proofs, the cocotb tests and the bring-up ladder.", ""]
    return "\n".join(out)


def check(root):
    plan = Plan(root)
    bad = list(plan.problems)
    try:
        cur = read(root, OUT)
    except OSError:
        cur = ""
    if not bad and cur != markdown(plan):
        bad.append(f"{OUT} is stale: run python3 docs/tools/vplan.py")
    for b in bad:
        print("  FAIL  " + b)
    mx = plan.matrix()
    print(f"vplan: {len(mx['rows'])} features x {len(mx['methods'])} methods, {mx['covered']} cells covered, "
          f"{mx['gaps']} gaps, {mx['mutants']} mutants, {len(bad)} problems")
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


def mutants(root):
    cfg = json.loads(read(root, CFG))
    meth = {m["kind"]: m for m in cfg["methods"]}
    sim = next(m for m in cfg["methods"] if m["kind"] == "make" and m.get("within"))
    rung = meth["rung"]
    gl = meth["cocotb"]
    f_sim = next(f for f in cfg["features"] if f.get("cells", {}).get(sim["key"]))
    t_sim = f_sim["cells"][sim["key"]][0]
    f_gl = next(f for f in cfg["features"] if f.get("cells", {}).get(gl["key"]))
    formal = meth["formal"]
    f_formal = next(f for f in cfg["features"] if f.get("cells", {}).get(formal["key"]))
    f_rung = next(f for f in cfg["features"] if f.get("cells", {}).get(rung["key"]))

    def drop_everywhere(c, key, i):
        for f in c["features"]:
            ids = f.get("cells", {}).get(key, [])
            if i in ids:
                ids.remove(i)
                if not ids:
                    f.setdefault("gaps", {})[key] = "dropped by a mutant"
    cases = [
        ("VPLAN.md is edited by hand", lambda r: mutate(r, OUT, "| feature |", "| hand-edited feature |")),
        ("a cell names a make target that does not exist",
         lambda r: edit_cfg(r, lambda c: next(f for f in c["features"] if f["name"] == f_sim["name"])["cells"][sim["key"]].append("no-such-target"))),
        ("a test is taken out of `make sim` but the plan still counts on it",
         lambda r: _drop_dep(r, sim["makefile"], sim["within"], t_sim)),
        ("a gate-level test becomes skipped at gate level",
         lambda r: _skip_test(r, gl["file"], f_gl["cells"][gl["key"]][0], gl["skip"])),
        ("a bring-up rung is renamed in its source",
         lambda r: mutate(r, rung["file"], f'"{f_rung["cells"][rung["key"]][0]}"', f'"{f_rung["cells"][rung["key"]][0]}x"')),
        ("a cell is emptied with no gap reason (its checks kept as infrastructure)",
         lambda r: edit_cfg(r, lambda c: _empty_cell(c, f_formal["name"], formal["key"]))),
        ("a cell names a proof that run.sh does not run",
         lambda r: edit_cfg(r, lambda c: next(f for f in c["features"] if f["name"] == f_formal["name"])["cells"][formal["key"]].append("no_such_module"))),
        ("a cell is both covered and marked not applicable",
         lambda r: edit_cfg(r, lambda c: next(f for f in c["features"] if f["name"] == f_sim["name"]).setdefault("na", {}).update({sim["key"]: "said not to apply"}))),
        ("a number is typed into a feature's description",
         lambda r: edit_cfg(r, lambda c: c["features"][0].update(what=c["features"][0].get("what", "") + " in 8 clocks"))),
        ("a check no feature claims (an orphan test)",
         lambda r: edit_cfg(r, lambda c: drop_everywhere(c, sim["key"], t_sim))),
        ("a mutation script's pattern stops matching",
         lambda r: edit_cfg(r, lambda c: c["mutants"][0].update(pattern="no such mutant (x)"))),
    ]
    caught = 0
    for name, fn in cases:
        tmp = tempfile.mkdtemp()
        try:
            dst = os.path.join(tmp, "repo")
            shutil.copytree(root, dst, ignore=shutil.ignore_patterns(".git", "*.vcd", "*.vvp", "sim_build", ".zig-cache*", "build", "runs", "node_modules"))
            fn(dst)
            r = subprocess.run([sys.executable, os.path.join(dst, "docs/tools/vplan.py"), "--check", "--root", dst],
                               capture_output=True, text=True)
            ok = r.returncode != 0
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        caught += ok
        print(("  caught  " if ok else "  MISSED  ") + name)
    print(f"vplan mutants: {caught}/{len(cases)} caught")
    return caught == len(cases)


def _empty_cell(c, name, key):
    f = next(f for f in c["features"] if f["name"] == name)
    for i in f["cells"].pop(key):
        c.setdefault("infrastructure", {}).setdefault(key, {})[i] = "kept by a mutant"


def _drop_dep(root, makefile, target, dep):
    p = os.path.join(root, makefile)
    s = open(p, encoding="utf-8").read()
    m = re.search(r"^" + re.escape(target) + r":([^\n]*)", s, re.M)
    deps = m.group(1).split()
    if dep not in deps:
        raise SystemExit(f"mutant no longer applies: {dep} not a prerequisite of {target}")
    deps.remove(dep)
    open(p, "w", encoding="utf-8").write(s[:m.start(1)] + " " + " ".join(deps) + s[m.end(1):])


def _skip_test(root, path, test, skip):
    p = os.path.join(root, path)
    s = open(p, encoding="utf-8").read()
    new, n = re.subn(r"@cocotb\.test\(\)(\s*\n\s*async def " + re.escape(test) + r"\b)",
                     "@cocotb.test(" + skip + r")\1", s)
    if n != 1:
        raise SystemExit(f"mutant no longer applies: {test} not found un-skipped in {path}")
    open(p, "w", encoding="utf-8").write(new)


def main():
    args = sys.argv[1:]
    root = os.path.abspath(os.path.join(HERE, "..", ".."))
    if "--root" in args:
        root = args[args.index("--root") + 1]
    if "--check" in args:
        sys.exit(0 if check(root) else 1)
    if "--mutants" in args:
        sys.exit(0 if mutants(root) else 1)
    plan = Plan(root)
    for b in plan.problems:
        print("  FAIL  " + b)
    with open(os.path.join(root, OUT), "w", encoding="utf-8") as f:
        f.write(markdown(plan))
    mx = plan.matrix()
    print(f"wrote {OUT}: {len(mx['rows'])} features, {mx['covered']}/{mx['cells']} cells covered, "
          f"{mx['mutants']} mutants, {len(plan.problems)} problems")
    sys.exit(1 if plan.problems else 0)


if __name__ == "__main__":
    main()
