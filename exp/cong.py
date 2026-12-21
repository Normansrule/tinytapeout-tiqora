"""Summarise an OpenROAD global-route congestion report: where the overflow is."""
import re, sys, collections
boxes = []
for line in open(sys.argv[1]):
    m = re.search(r"bbox = \(([\d.]+), ([\d.]+)\) - \(([\d.]+), ([\d.]+)\) on Layer (\S+)", line)
    if m:
        boxes.append(tuple(float(v) for v in m.groups()[:4]) + (m.group(5),))
print("overflow boxes:", len(boxes))
grid = collections.Counter((int(b[0] // 100) * 100, int(b[1] // 100) * 100, b[4]) for b in boxes)
for (x, y, l), n in sorted(grid.items(), key=lambda kv: -kv[1])[:40]:
    print(f"  x {x:5d}-{x+100:<5d} y {y:5d}-{y+100:<5d} {l:6s} {n}")
