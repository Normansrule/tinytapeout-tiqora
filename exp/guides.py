"""Per-net global-route guide length from an OpenROAD guide file (throwaway)."""
import sys, collections
length = collections.Counter(); boxes = collections.Counter()
net = None
for line in open(sys.argv[1]):
    s = line.split()
    if not s:
        continue
    if len(s) == 1 and s[0] not in "()":
        net = s[0]
    elif len(s) == 5:
        x0, y0, x1, y1 = (int(v) for v in s[:4])
        length[net] += (max(x1 - x0, y1 - y0)) / 1000
        boxes[(x0 // 200000 * 200, y0 // 200000 * 200)] += 1
tot = sum(length.values())
print(f"guide length total {tot:.0f} um over {len(length)} nets; longest 30:")
for n, l in length.most_common(30):
    print(f"  {l:8.0f} um  {n}")
print("guide boxes per 200 um tile (top 25):", boxes.most_common(25))
