"""Floorplan variant for the congestion experiment (throwaway): patches core.json."""
import json, sys, pathlib
sys.path.insert(0, "syn/targets")
import tapeout as T
tgt, box, dens, rout = sys.argv[1], float(sys.argv[2]), int(sys.argv[3]), sys.argv[4] == "1"
tie = len(sys.argv) < 6 or sys.argv[5] == "1"
w = T.load_world()
t = w["targets"][tgt]
W, H = t["floorplan"]["die_um"]
cx, cy, b = round(W / 2), round(H / 2), box / 2
t["floorplan"]["logic_box_um"] = [cx - b, cy - b, cx + b, cy + b]
p = pathlib.Path(f"targets/{t['_stem']}/core.json")
cfg = json.loads(p.read_text())
cfg["FP_OBSTRUCTIONS"] = T.row_obstructions(t)
cfg["PL_SOFT_OBSTRUCTIONS"] = T.soft_obstructions(t)
cfg["PL_TARGET_DENSITY_PCT"] = dens
cfg["PL_ROUTABILITY_DRIVEN"] = rout
cfg["DESIGN_REPAIR_TIE_FANOUT"] = tie
p.write_text(json.dumps(cfg, indent=4) + "\n")
print("logic box", t["floorplan"]["logic_box_um"], "density", dens, "routability", rout, "tie fanout repair", tie)
