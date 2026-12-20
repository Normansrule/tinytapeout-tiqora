#!/usr/bin/env python3
"""spectrum.py — the one colour system every generated picture in the repository uses.

Shared unchanged by tiqora-skywater130 and tinytapeout-tiqora. A colour means
something: the chip atlas sorts every block into one of six categories, and each
category owns one hue, everywhere it is drawn (the README banner, the feature
cards, the blueprint, the datasheet badges, the explorer site). A seventh hue,
evidence, marks proof: tests, measurements, status.

Each hue has four values, one pair per theme:
  ink     text and thin lines on a light page   (4.5:1 or more against #ffffff)
  ink_d   text and thin lines on a dark page    (4.5:1 or more against #0d1117)
  fill    solid shapes on a light page          (3:1 or more against #ffffff)
  fill_d  solid shapes on a dark page           (3:1 or more against #0d1117)
  wash    a pale tint behind light-page text    (ink keeps 4.5:1 on it)
  wash_d  a deep tint behind dark-page text     (ink_d keeps 4.5:1 on it)

It also draws the small labels the datasheet uses for its evidence and status
columns, one SVG per label in docs/images/badges/ (light and dark inside each file).

    python3 docs/tools/spectrum.py           write docs/images/badges/*.svg
    python3 docs/tools/spectrum.py --check   every pair above meets its ratio; the badges are current
"""
import pathlib
import sys
from html import escape

ROOT = pathlib.Path(__file__).resolve().parents[2]
BADGES = ROOT / "docs/images/badges"

ORDER = ["interface", "compute", "memory", "timing", "control", "pins", "evidence"]

HUES = {
    "interface": {"ink": "#1d5fd1", "ink_d": "#6cb4ff", "fill": "#2f7cf6", "fill_d": "#4a9dff",
                  "wash": "#e8f1ff", "wash_d": "#0f2240"},
    "compute":   {"ink": "#b8400b", "ink_d": "#ff9a62", "fill": "#ea5f1a", "fill_d": "#ff7a3d",
                  "wash": "#fff0e6", "wash_d": "#33190b"},
    "memory":    {"ink": "#0b7a52", "ink_d": "#45dba0", "fill": "#13a06c", "fill_d": "#25c486",
                  "wash": "#e3f8ef", "wash_d": "#0a2a1f"},
    "timing":    {"ink": "#935300", "ink_d": "#ffbf3c", "fill": "#c98200", "fill_d": "#ffb000",
                  "wash": "#fff4dc", "wash_d": "#2e2006"},
    "control":   {"ink": "#b0236e", "ink_d": "#ff85c2", "fill": "#e0368c", "fill_d": "#ff5aa8",
                  "wash": "#fde8f2", "wash_d": "#33102a"},
    "pins":      {"ink": "#3d7a0c", "ink_d": "#a6e26a", "fill": "#4f9a12", "fill_d": "#8fd14f",
                  "wash": "#ecf7e1", "wash_d": "#17260b"},
    "evidence":  {"ink": "#6a3fc8", "ink_d": "#b79cff", "fill": "#8257e5", "fill_d": "#a27dff",
                  "wash": "#f1ebff", "wash_d": "#1e1538"},
}

WORDS = {"interface": "talks to the outside: QSPI, UART, GPIO, the host link",
         "compute": "the processor datapath",
         "memory": "storage: register file, ROM table, event queue",
         "timing": "the shared timing unit",
         "control": "decode, arbitration and glue",
         "pins": "the Tiny Tapeout pin wrapper",
         "evidence": "tests, measurements and status"}

LIGHT_BG, DARK_BG = "#ffffff", "#0d1117"


def css_vars(prefix="--h-"):
    """CSS custom properties for both themes: (light declarations, dark declarations)."""
    light = "".join(f"{prefix}{k}:{HUES[k]['ink']};{prefix}{k}-f:{HUES[k]['fill']};{prefix}{k}-w:{HUES[k]['wash']};" for k in ORDER)
    dark = "".join(f"{prefix}{k}:{HUES[k]['ink_d']};{prefix}{k}-f:{HUES[k]['fill_d']};{prefix}{k}-w:{HUES[k]['wash_d']};" for k in ORDER)
    return light, dark


def _lin(c):
    c = c / 255
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def luminance(hexcol):
    h = hexcol.lstrip("#")
    r, g, b = (int(h[i:i + 2], 16) for i in (0, 2, 4))
    return 0.2126 * _lin(r) + 0.7152 * _lin(g) + 0.0722 * _lin(b)


def contrast(a, b):
    la, lb = sorted((luminance(a), luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def problems(hues=HUES):
    out = []
    for k in ORDER:
        h = hues[k]
        for key, bg, need in (("ink", LIGHT_BG, 4.5), ("ink_d", DARK_BG, 4.5), ("fill", LIGHT_BG, 3.0),
                              ("fill_d", DARK_BG, 3.0), ("ink", h["wash"], 4.5), ("ink_d", h["wash_d"], 4.5)):
            r = contrast(h[key], bg)
            if r < need:
                out.append(f"{k}.{key} on {bg}: {r:.2f}:1, needs {need}:1")
    return out


# name -> (words on the badge, hue); "todo" is drawn in the page's own grey
BADGE = {"measured": ("measured", "evidence"), "design": ("by design", "interface"),
         "estimate": ("estimate", "timing"), "done": ("done", "memory"), "doing": ("in progress", "timing"),
         "todo": ("not started", None), "blocked": ("blocked", "compute")}
GREY = {"ink": "#59636e", "ink_d": "#9198a1", "fill": "#8c959f", "fill_d": "#6e7681", "wash": "#f6f8fa", "wash_d": "#161b22"}


def badge(name):
    words, hue = BADGE[name]
    h = HUES[hue] if hue else GREY
    w = round(7.1 * len(words) + 22)
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="20" viewBox="0 0 {w} 20" role="img" '
            f'aria-label="{escape(words)}"><title>{escape(words)}</title><style>'
            f'rect{{fill:{h["wash"]};stroke:{h["fill"]}}}text{{fill:{h["ink"]}}}'
            f'@media (prefers-color-scheme:dark){{rect{{fill:{h["wash_d"]};stroke:{h["fill_d"]}}}text{{fill:{h["ink_d"]}}}}}'
            f'</style><rect x=".75" y=".75" width="{w - 1.5}" height="18.5" rx="9.25" stroke-width="1.5"/>'
            f'<text x="{w / 2:g}" y="14" text-anchor="middle" font-family="-apple-system, BlinkMacSystemFont, \'Segoe UI\', '
            f'Helvetica, Arial, sans-serif" font-size="11.5" font-weight="600">{escape(words)}</text></svg>\n')


def main():
    if "--check" in sys.argv:
        bad = problems()
        css = (ROOT / "docs/site/lib/exhibit.css").read_text()
        light, dark = css_vars()
        for what, want in (("light", f":root {{ {light} }}"), ("dark", f':root[data-theme="dark"] {{ {dark} }}'),
                           ("always-dark", f":root {{ {dark.replace('--h-', '--hd-')} }}")):
            if want not in css:
                bad.append(f"docs/site/lib/exhibit.css: the {what} spectrum differs from spectrum.py")
        for name in BADGE:
            f = BADGES / f"{name}.svg"
            if not f.exists() or f.read_text() != badge(name):
                bad.append(f"{f.relative_to(ROOT)} is missing or stale: run python3 docs/tools/spectrum.py")
        broken = dict(HUES, timing=dict(HUES["timing"], ink="#ffbf3c"))   # a dark-theme ink used on white
        if not problems(broken):
            bad.append("mutant: a light ink of 1.7:1 was not caught")
        for b in bad:
            print("spectrum:", b)
        if bad:
            sys.exit(1)
        worst = min(contrast(HUES[k][key], bg) for k in ORDER for key, bg in (("ink", LIGHT_BG), ("ink_d", DARK_BG)))
        print(f"spectrum: {len(ORDER)} hues and {len(BADGE)} badges; every ink 4.5:1 or more on its page and its wash (worst {worst:.2f}:1), "
              "every fill 3:1 or more; mutant caught")
        return
    BADGES.mkdir(parents=True, exist_ok=True)
    for name in BADGE:
        (BADGES / f"{name}.svg").write_text(badge(name))
    print(f"spectrum: wrote {len(BADGE)} badges to {BADGES.relative_to(ROOT)}")
    for k in ORDER:
        h = HUES[k]
        print(f"{k:10} ink {h['ink']} {contrast(h['ink'], LIGHT_BG):.2f}  ink_d {h['ink_d']} {contrast(h['ink_d'], DARK_BG):.2f}"
              f"  fill {contrast(h['fill'], LIGHT_BG):.2f}  fill_d {contrast(h['fill_d'], DARK_BG):.2f}")


if __name__ == "__main__":
    main()
