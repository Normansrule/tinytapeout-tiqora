# Inside a gate: notes

The "Inside a gate" page (`docs/site/views.html`) shows Tiqora-Serial at four
depths (RTL, sky130 gates, transistors, layout) plus a state-machine and
connection view, all linked: choosing a register, gate, transistor or state
shows it in every view that can. This file records how it is built, how each
view is checked, and what was found on the way. Dates are when a result was
measured; every number says how it was obtained.

The page, its tools and its checks are the same files as in Tiqora
(`tiqora-skywater130`), byte for byte. Only three files are this chip's
own: `docs/views/chip.json` (top module, where the page opens, which module
the connections view starts from, the lockstep runs and the mutant targets),
`docs/views/page.html` (the words) and `test/views/tb_lockstep.sv` (the
bench). Tiqora-Serial has no processor, so there is no instruction table
(`"isa": null`), and `views_isa.py` is not in this repository.

FinFETs: SkyWater 130 nm is a planar process. The page's FinFET drawing is a
labelled comparison sketch (`illustrative` badge), not part of the chip.

## Pipeline

| stage | tool | needs | output |
|---|---|---|---|
| A | `docs/tools/views_synth.py <sc_hd dir>` | Yosys 0.33, the sky130 PDK, KLayout | `docs/views/netlist.json`, `docs/views/cells.json` |
| B | `docs/tools/views_build.py` | Python only | `docs/site/data/views.json`, `docs/site/pages/views.html` |
| site | `docs/tools/build_site.py` | Python only | `docs/site/views.html` |

Regenerate after an RTL change (stage A needs the PDK, so it runs locally):

    python3 docs/tools/views_synth.py $PDK_ROOT/sky130A/libs.ref/sky130_fd_sc_hd
    python3 docs/tools/views_build.py
    python3 docs/tools/build_site.py
    make -C test views

## How each view is checked (`make -C test views`, also `.github/workflows/views.yaml`)

Measured 2026-11-23 in the cloud container (Yosys 0.33, KLayout 0.30.14,
Icarus 12.0, Playwright 1.63.0 / Chromium):

| link | command | result |
|---|---|---|
| layout == transistors | `python3 docs/tools/views_lvs.py` | 65 cells, 615 transistors matched, 0 mismatches |
| (independent) | `python3 test/views/mini_lvs.py` | 65 cells, 615 transistors: every channel's type, W, L matches SPICE, 0 mismatches |
| transistors == liberty gate | `python3 docs/tools/views_switch.py` | 65 cells, 2,126 input states, 0 mismatches |
| gates == RTL | `make -C test views-lockstep` | 6 runs × 200,000 clocks; three with random 3-clock resets (17, 12 and 10 of them); all 24 output and enable pins equal every clock (v29 adds a seventh, `TIMEOUT`, run: see below) |
| diagram == behaviour | `python3 test/views/fsm_check.py` | 1,200,000 per-clock state samples, 0 errors; tp_uart_rx 10/10 edges, 4/4 states; `chip.json` `fsm_gaps` is empty, so losing any edge fails (one run alone takes 9/10: 1 error) |
| page links | `python3 test/views/check_views.py` | 12,664 references, 0 errors, build is deterministic |
| page in a browser | `node test/views/page_test.js` | 167 checks: page simulator equals Python on all 2,148 states node by node; all 58 groups draw; every link, keyboard, light/dark, reduced motion, no-JS fallback |
| mutants | `python3 test/views/mutants.py` | 15 mutants (the 3 instruction-table mutants do not apply), 18 check-failures expected, 18 caught, 0 survived (2026-11-24: `--quick` run, 16 caught, plus the new `fsm-coverage`, caught as tp_uart_rx edge 2->0 untaken when only the first run is kept; `page-pmos` from the 2026-11-23 run, page unchanged); the gate swap is caught at clock 5,046 of a 200,000-clock run, the inverted transmit bit at clock 4,612 |

### The lockstep bench

`test/views/tb_lockstep.sv` drives both copies with what a host really
sends, on `ui_in[3]` at the chip's 434 clocks a bit: pings, register reads,
register writes with four data bytes, stray bytes (which get a NAK), and
start-bit glitches shorter than half a bit (which must be ignored). The gaps
between commands are random, sometimes shorter than the reply. The capture
pins toggle at random.

Without resets the runs took 9 of the receiver's 10 diagram edges: the one
missing was S_DATA to S_IDLE, which only a reset causes. The three `RESETS`
runs take it, so the diagram is fully covered.

The host port's frame timeout (v29: a command cut short is dropped after
2^11 bit times = 888,832 clocks of silence) is far longer than a
200,000-clock run, so those six runs never reach it, and the 7 flip-flops it
added (and the transmitter's idle timer) would be compared only while they
count. The seventh run, `7:TIMEOUT` (`VIEWS_TIMEOUT_CYCLES`, 2,200,000
clocks), cuts every 8th command short (1 to 5 bytes of a read or write)
and leaves a silence that alternately ends with the next byte just inside the
timeout (it continues the cut frame) and just past it (the frame is dropped
and the byte is a command). The bench counts, on the RTL side, frames dropped
by the timeout and fails unless both cases happened. Checked by hand
2026-12-20 on the v29 netlist: an RTL copy whose timeout never fires, and
one whose timeout is half as long, each failed the run on output pins
(first mismatch at clock 2,035,480 and 529,620), with the gates unchanged.

## Decisions and findings

- **One state machine, not two.** Yosys's `fsm` pass extracted and recoded
  `tp_uart_rx.state` (2 bits → 4 one-hot flip-flops). It did not extract
  `tp_host_uart.state` ("Users of register don't seem to benefit from
  recoding"), so that register is drawn as ordinary gates, not as a diagram.
  The page shows what synthesis made.
- **Hierarchical synthesis costs 15% here.** The page keeps the module
  hierarchy so a gate can be traced to its module: 24,553.5 µm², 2,871 cells.
  Flattened (`make -C test area`, re-measured 2026-11-23): 21,322 µm², 2,529
  cells. Same Yosys, same liberty, same 58 banned cells. On Tiqora the gap is
  4%; not investigated further. The page states the hierarchical number.
- **The state-encoding regex needed `\s+`.** Yosys pads the state index in
  its encoding table; the first parse of this chip found the receiver with 0
  states. Fixed in `views_synth.py` in both repositories.
- **Bugs this port found in the shared page**, fixed in both repositories:
  only the 2-pixel lines of a transistor symbol took a click (on `a211oi_1`
  the centre hit the background); and in Tiqora the connections box for a
  module inside a generate block (`g_cpu.u_core`) could not be opened. The
  connections check now wants exactly one working box per submodule, not "at
  least 3".
- **The mutant baseline now includes lockstep.** Before a mutant counts as
  caught by lockstep, the unmutated copy must pass both lockstep runs.

## v29 merge (2026-12-20)

Branch `v29-views`: v28 with `fsm-coverage` (and so `soc-views`) merged in.
Stage A was rerun on v28's RTL (Yosys 0.33, open_pdks 1.0.471 sky130_fd_sc_hd);
`views_synth.py --check` on the unmerged branch reproduced its committed JSON
first, so every change in `netlist.json` comes from the RTL.

- **Two parameter sets of one module were merged into one.** v28 instantiates
  `tp_drive` with `W=15` (twice) and `W=60` in `tp_nregfile`. `views_synth.py`
  keyed modules by RTL name, so the last variant overwrote the other and the
  gate netlist connected 15-bit nets to a 60-bit port (Icarus padded them and
  warned; lockstep still passed because the extra bits were unused). Fixed:
  when one RTL module is built with more than one parameter set, each variant
  is named `<module>__<parameters>` (`tp_drive__W15`, `tp_drive__W60`) and
  records its RTL module in `"rtl"`. New checks: `netlist_v.py` fails when a
  submodule pin's width differs from the module's port (it failed on the
  merged netlist: `tp_nregfile.u_sela_drv: pin a has 15 bits, module tp_drive
  port has 60`), and `check_views.py` fails when a variant's name or RTL
  module is wrong. New mutants: `netlist-port-width`, `link-module-rtl`.
  FIXED AND VERIFIED.
- **The page failed v28's `site_lint.py`.** `#views button { color: inherit }`
  outranked `.vw-chip[aria-pressed]`, so a selected chip drew ink on the
  accent colour (2.63:1); a selected module's count was 4.45:1; gate labels
  were 8 px on screen at the default zoom; chip counts 10.7 px; the checks
  list ran 113 characters a line. Fixed in `views.css` (the button rule moved
  under `:where()`, labels 11.5 px, counts 0.7 rem, list 68 ch). After:
  `site_lint: 8 pages, light and dark, 1280 and 390 px wide: no design faults`.
  FIXED AND VERIFIED.
- **Measured on v29-views** (`make -C test views`): lockstep 6 runs x 200,000
  clocks, 0 mismatches; `fsm_check` tp_uart_rx 10/10 edges, 1,200,000
  clock-steps, 0 errors; `views_switch` 65 cells, 2,142 input states, 0
  mismatches; `views_lvs` and `mini_lvs` 65 cells, 631 transistors, 0
  mismatches; `check_views` 11 modules, 12,528 references, 0 errors;
  `page_test` 167 checks, 0 failures; mutants 20 caught, 0 survived.

- **Measured on v29** (v29-views + the frame timeout, views data
  regenerated from the new RTL with `views_synth.py`, `views_build.py`,
  `build_site.py`; `make -C test views`, 2026-12-20): 2,740 cells,
  24,317.1 µm², 28,006 transistors on the page (tp_host_uart 43 -> 50
  flip-flops); lockstep 7 runs (6 x 200,000 clocks as before, plus
  `TIMEOUT` 2,200,000 clocks: 2 cut frames, 1 dropped by the frame timeout,
  1 continued by a byte in time), 0 mismatches; `fsm_check` tp_uart_rx 10/10
  edges, 3,400,000 clock-steps, 0 errors (the transmitter's idle timer added
  no state machine: Yosys still extracts only the receiver, so `fsm_gaps`
  stays empty); `views_switch` 66 cells (the new RTL uses one more cell
  type), 2,222 input states, 0 mismatches; `views_lvs` and `mini_lvs` 66
  cells, 627 transistors, 0 mismatches; `check_views` 11 modules, 60 groups,
  12,653 references, 0 errors; `page_test` 171 checks, 0 failures; mutants
  20 caught, 0 survived. The inverted-transmit-bit mutant is still caught at
  clock 4,612, the gate swap at 5,046.
- **A page-test click that depended on label length.** With the new
  netlist the page opens on a gate that is a `nor2_1`, whose first
  transistor's drain label (`n109_297`) widens its group so far that the
  centre of the group's box, where Playwright clicks, falls beside the
  transistor's hit box, on the bare SVG: `page_test.js` timed out. The page
  was right (the transistor symbol takes the click); the test now clicks the
  transistor's hit box (`rect.hit`). FIXED AND VERIFIED (171 checks, 0
  failures); `test/views/page_test.js` is shared with Tiqora, so the same
  change goes there.

## Not covered

- The layout view shows standard cells, not the routed chip (that is the
  Physical design page).
- No timing, power or analog behaviour; no claim about silicon.
- Bulk terminals are left out of LVS (every PMOS body is VPB, every NMOS
  body VNB in these cells).
