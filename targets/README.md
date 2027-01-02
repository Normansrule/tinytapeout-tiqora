# Tape-out targets

Tiqora-Serial has one register-transfer level (RTL) core and several ways to make it
into a chip. Tiny Tapeout is one of them. This folder describes the others,
and `syn/targets/tapeout.py` turns each description into a ready LibreLane
3.0.14 configuration, generates the frame wrappers, checks everything, and
applies the same signoff gates to every hardened run.

Current numbers for every target are in [STATUS.md](STATUS.md), which is
generated. Nothing there is estimated: each number names the command and
the tool version that produced it.

## The targets

| Target | What it is for | Top | Built by |
|---|---|---|---|
| `tt-sky130` | Tiny Tapeout shuttle tile (the current submission) | `tt_um_normansrule_tiqora_serial` | `.github/workflows/gds.yaml` |
| `sky130-macro` | a hard macro for any sky130 chip: your own SoC, a multi-project die, another user area | `tiqora_serial_macro` | `targets.yaml`, LibreLane |
| `caravel-sky130` | the Efabless Caravel user project area (the chipIgnite harness) | `user_project_wrapper` around `tiqora_serial_caravel_core` | `targets.yaml`, two LibreLane stages |
| `openframe-sky130` | the Efabless Openframe padframe: Tiqora-Serial is the whole chip, 44 GPIO, no management core | `openframe_project_wrapper` around `tiqora_serial_openframe_core` | `targets.yaml`, two LibreLane stages |
| `gf180-macro` | the same macro on GlobalFoundries gf180mcuD, 5 V cells | `tiqora_serial_macro` | `targets.yaml`, LibreLane |
| `ihp-macro` | the same macro on IHP SG13G2 (130 nm, 1.2 V cells), for IHP's open shuttles | `tiqora_serial_macro` | `targets.yaml`, LibreLane |

Every target builds the same core: the Tiny Tapeout source list in
`info.yaml` minus the Tiny Tapeout top (rule T2). What a target adds is a
top, a process design kit (PDK), a die, a clock and, for a frame, a pin map.

```
src/targets/tiqora_serial_macro.sv   plain-pin macro (hand-written, small)
src/targets/tiqora_serial_caravel_core.sv   generated: Caravel pad logic + the macro
src/targets/user_project_wrapper.sv  generated: Caravel's fixed wrapper, wiring only
src/targets/tiqora_serial_openframe_core.sv generated: Openframe pad logic + the macro
src/targets/openframe_project_wrapper.sv  generated: Openframe's fixed wrapper
targets/<name>.toml                  one file per target: the only thing you edit
targets/<name>/config.json           generated LibreLane config (macros)
targets/<name>/core.json, wrapper.json    generated LibreLane configs (frames)
targets/caravel-sky130/user_defines.v     generated Caravel GPIO power-on modes
targets/results/<name>.json          measured synthesis and timing
targets/_mutants.toml                RTL mutants for the lockstep bench
syn/targets/                         the shared tool and PDK / frame facts
```

`syn/targets/` is byte-identical in this repo and in Tiqora (tiqora-skywater130)
(`docs/shared_flow.sha256`, checked by `make -C test shared`).

## Commands

```bash
python3 syn/targets/tapeout.py list          # the targets
python3 syn/targets/tapeout.py check         # rules T1-T13 below
python3 syn/targets/tapeout.py generate      # after editing a targets/*.toml
make -C test targets                         # check + lint + lockstep bench + all mutants

# measured synthesis and pre-layout timing, with a real PDK:
python3 syn/targets/tapeout.py synth sky130-macro --pdk-root ~/pdk --pdk-label "open_pdks ..."
python3 syn/targets/tapeout.py sta   sky130-macro --pdk-root ~/pdk   # needs OpenSTA (`sta`)

# full hardening (what CI runs; Docker and an hour or more per target):
pip install librelane==3.0.14
python3 syn/targets/tapeout.py harden sky130-macro
python3 syn/targets/tapeout.py signoff sky130-macro targets/sky130-macro/runs/core/final/metrics.json

# gate-level lockstep (G7) on any netlist, with the PDK's own cell models:
python3 syn/targets/tapeout.py glsim sky130-macro --pdk-root ~/pdk --netlist <netlist.v> --mutants
# the same, and on a mismatch walk the first X on an output back to its source:
python3 syn/targets/tapeout.py glsim sky130-macro --pdk-root ~/pdk --netlist <netlist.v> --xtrace
```

`--pdk-root` is the directory that holds `sky130A/`, `gf180mcuD/` or
`ihp-sg13g2/` (a Ciel store such as `~/.ciel` works too).

## What is checked, and how each check is itself tested

`tapeout.py check` (rule numbers are in the tool's header):

- **T1** each target file has the keys its kind needs and a known PDK.
- **T2** every target builds the shared core first.
- **T3** the Tiny Tapeout target agrees with `info.yaml` and `src/config.json`.
- **T4** a frame's pin map: pads exist, none is reserved (Caravel pads 0-4),
  none is used twice, every macro pin reaches a pad, the clock pad is an input.
- **T5** every generated file matches what the tool generates now.
- **T6** every LibreLane variable is a current LibreLane 3.0.14 name
  (`syn/targets/librelane_vars.json`, taken from the pinned wheel). The
  upstream Caravel and Openframe configs use OpenLane 2 names, several of
  which LibreLane 3 has dropped or renamed; the generated configs use the
  new names.
- **T7** a generated wrapper has exactly the ports of the pinned upstream
  wrapper (`syn/targets/frames.json`, extracted by `tapeout.py
  refresh-frames` from efabless/caravel_user_project f534826 and
  efabless/caravel_openframe_project c3946a4).
- **T8** synthesised cell area fits the die under the target's cap.
- **T9** every key a sky130 target inherits from the Tiny Tapeout config
  (`inherit_tt`) exists in `src/config.json`, is a LibreLane variable and is
  not also set in the target's own `[librelane]` table. The tile's slew,
  RC and repair settings are measured fixes; inheriting them by name keeps
  every sky130 target on the same numbers. `inherit_tt` may also name
  `meta.substituting_steps`, the tile's extra flow steps (a second post-route
  design repair), which then may not be set by the target as well.
- **T10** a target's `substituting_steps` (its own `[substituting_steps]`
  table, or inherited) name steps of LibreLane 3.0.14's Classic flow, so
  the run inserts the step the file means instead of failing to start.
- **T11** a macro's `[pnr_limits]` (max transition, max capacitance) are
  only tighter than the PDK's limits, and no SDC file is set by hand. The
  tool generates `pnr.sdc` (LibreLane's `base.sdc`, then the tighter limits)
  for place and route and `signoff.sdc` (`base.sdc` alone) for signoff.
  Signoff has to be pinned: with only `PNR_SDC_FILE` set, LibreLane's signoff
  STA read the place-and-route SDC as well (measured, run 50752563250: the
  signoff limit became 2.0 ns), and the gates would count against a limit
  the target chose rather than the PDK's.
- **T12** a carrier core that faces its frame: the core lies inside the
  frame die, its row bands and logic box inside the core, its
  `pin_order.cfg` names exactly the core's signal pins, and every pin, at
  the place LibreLane's IO placer gives it (worked out from the file and
  the PDK's tracks in `pdks.toml` `io_pins`), sits on the same side as its
  frame pin and no further along the edge than the gap between core and
  die edge.
- **T13** a target's `[lockstep]` table, which changes its bench and G7 for
  a feature build (`defines`, `rtl`, `programs`, `netlist_mutants`,
  `harden_mutants`): only known keys, every feature define the target
  synthesises with (`[design] defines`) also a bench define, extra RTL that
  exists, programs that `test/Makefile` `prog` builds, netlist mutants of
  the form `net-stuck:NET[i]`. No target here has one (Tiqora's
  `sky130-macro-modes` does), so the rule has nothing to check here and its
  mutants are skipped.

`make -C test targets` also runs `test/tb_targets.sv`: the plain macro, the
generated Caravel top and the generated Openframe top run in lockstep with
the Tiny Tapeout top on the same host commands at the real 115,200 baud
(ping, configure, pulse two triggers, read status, pop an event, a bad
command), with random capture inputs, and every output pin and output
enable is compared on every clock from reset on. It also checks pad rules:
input pads never drive, an Openframe pad that drives is in a driving mode.

Each check has mutants (`tapeout.py mutants`, `tapeout.py rtl-mutants`):
37 broken target descriptions, 490 broken or missing signoff metrics and 8
broken RTL lines or pin maps, each of which must make the check fail.

## Signoff gates

`tapeout.py signoff` reads a LibreLane `final/metrics.json`. A missing metric
fails its gate: an unreported number is not a passing one.

| Gate | Passes when |
|---|---|
| G1 | setup slack ≥ the target's floor at **every** STA corner (LibreLane itself only fails on typical corners by default) |
| G2 | hold slack ≥ the floor at every corner |
| G3 | router DRC, Magic DRC, KLayout DRC, illegal overlaps, LVS errors and antenna nets are all 0 |
| G4 | max slew, capacitance and fanout violations within the target's allowance at every corner |
| G5 | no unmapped cells, synthesis check errors or power-grid violations |
| G6 | placed utilisation under the target's cap |
| G7 | the routed netlist (`final/nl`) runs `tb_targets.sv` in lockstep with the RTL Tiny Tapeout top, on the PDK's own cell models (Icarus Verilog) |

G7 has its own mutants: `glsim --mutants` turns every inverter in the
netlist into a buffer, then ties the widest output port to 0; the bench
must fail both. Two simulator facts it handles: sky130 and gf180 models
need `FUNCTIONAL` and a unit delay, and the IHP models feed their flops only
from `$setuphold` delayed copies that Icarus never drives, so a copy of the
model drives each `delayed_X` from `X` (`gl_drive_delayed` in `pdks.toml`).
`glsim --mutants` also checks one netlist change that must not matter: every
use of the clock goes through eight more zero-delay buffers (`clock-tree`),
as clock-tree synthesis adds, so a flip-flop sees the edge a few delta
cycles later; the bench must give the same result. It can, because the bench
leaves reset and starts the host on a falling edge, away from the race.
When G7 fails, `harden` (and `glsim --xtrace`) dumps the netlist instance
until the first mismatch and walks the first X on an output pin back to its
source: a flip-flop never loaded since time 0, a cell whose output went X
with every input known, a constant X or a top input. Diagnostics only.

The `harden` job in `.github/workflows/targets.yaml` runs LibreLane for each
target and then these gates; the job fails when a gate fails, and its log ends
with the whole metrics file and the gate table.

## Choices made for each target, and why

- **Clock.** `sky130-macro` and `openframe-sky130` use 20 ns, as on Tiny
  Tapeout, where the same RTL met setup at all nine corners (+1.43 ns at
  max_ss, gds run 40624495043 on branch real-numbers-main). Caravel uses 25 ns because that is
  caravel_user_project's own setting for `wb_clk_i`; the baud rate is
  clk / 434, so it follows that clock. `gf180-macro` uses 45 ns, set from its
  measured routed slack at 40 ns plus about 5% margin (see its file). Pre-layout timing in STATUS.md has no
  wires and an ideal clock, so it is a bound, not a rating.
- **Routing and timing repair**: `CTS_SINK_CLUSTERING_SIZE` 10 keeps clock
  leaves within the fanout limit of 10 (the Tiny Tapeout run had 29 fanout
  violations at CTS leaves without it, gds run 43765684876). Macros stop at met4 with
  a single-layer power grid so a frame can route met5 over them.
- **Caravel** takes its clock from `wb_clk_i` and its reset from `wb_rst_i`,
  and puts the capture inputs on pads 8-15, the trigger and status outputs on
  16-23, serial RX on 24 and the event-head outputs on 25-31. The Wishbone, logic-analyser and interrupt outputs are left
  undriven, as in the upstream example. `user_defines.v` sets each used pad's
  power-on mode; unused pads stay with the management core.
- **Openframe** takes its clock from pad 38 and puts the UART where the upstream
  example SoC has it (5 and 6). Every pad's digital mode comes from the
  example's own encodings. The core drives the other seven static pad
  controls (analog, hold, input-buffer mode, trip point, slew) to 0, so
  every wrapper net runs from the core to one pad. Upstream ties four of
  them to `gpio_loopback_zero` in the wrapper instead; with those ties the
  router could not reach 24 left-edge pins.
  Upstream's Openframe floorplan template declares its supply pins as
  signal pins; the wrapper stage reads a copy with those 14 pins marked
  as power or ground and nothing else changed (`template_power_pins` in
  `syn/targets/frames.toml`), as the Caravel template already marks them.
  That copy also lengthens every pin shape 0.5 um into the die
  (`template_pin_extend_um`): upstream's pins reach 0.28 um in, short of a
  routing track on the left and bottom edges, and detailed routing stopped
  with 22 pins it could not reach (DRT-1231).
- **Carrier floorplan (Caravel and Openframe).** The core fills the frame
  but for a margin (Caravel 40 um, Openframe 100 um, inside its power ring),
  with each core pin opposite the frame pin it is wired to
  (`pin_order.cfg`, generated from the frame template's pin positions in
  `frames.json`). The wrapper is wiring only, so its wires are now the
  margin, not millimetres: with a 380 um core in one corner, every pad wire
  in the cell-less wrapper failed max slew and capacitance (about 1 mm of
  sky130 met3 is already 0.2 pF), and repeaters cannot go where there are
  no powered rows. The long pad wires are inside the core, where design
  repair buffers them. Rows exist only in 30 um bands every 400 um and a
  logic box in the middle (`row_bands_um`, `logic_box_um`,
  `FP_OBSTRUCTIONS`), so the core is not millimetres of fill cells; every
  band runs the full width, so each row crosses the core's power stripes.
  Global placement may use only the logic box (`PL_SOFT_OBSTRUCTIONS` on
  the rest): left free, it spread the logic over the whole die towards the
  pins and the core's own paths failed setup by tens of nanoseconds.
  Repair buffers, tie cells and the clock tree still go into the bands.
  With most of the die blocked, global placement diverged at its default
  step bound and left a fifth of the cells overlapping, which detailed
  routing could not untangle; a smaller bound (`PL_MAX_PHI_COEFFICIENT`
  1.02) converges. The cells wired to one side's pins still gather at that
  side of the box, so the box is filled to 20% only and each cell is
  padded by two sites on either side in global placement.
- **gf180** changes nothing in the RTL: the core has no technology cells.
- **IHP SG13G2** changes nothing in the RTL either. Its cell rows are
  3.78 um tall against sky130's 2.72, so the same logic is about twice the
  area; the die is sized from measured synthesis area. The clock root
  buffer is spaced into a real tree (`CTS_DISTANCE_BETWEEN_BUFFERS`),
  because the library's fanout limit is 8.
- **Not targets:** LibreLane pins three PDK families (`pdk_hashes.yaml`:
  sky130, gf180mcu, ihp-sg13g2), and each has a target here. IHP's
  SG13CMOS5L is in Ciel 3.2.0 but has no LibreLane configuration; the open
  55 nm ICsprout kit is in neither; the predictive kits (FreePDK45, ASAP7)
  cannot be manufactured.

## Adding a target

1. Copy the closest `targets/*.toml` and edit it. For a new frame, add it to
   `syn/targets/frames.toml` (with its pinned source) and run
   `tapeout.py refresh-frames`; for a new PDK, add it to `pdks.toml` with the
   files its numbers come from.
2. `python3 syn/targets/tapeout.py generate`, then `check`.
3. Add the new top to `test/tb_targets.sv` and `make -C test targets`.
4. Add the target to the `harden` matrix in `.github/workflows/targets.yaml`.

## Not done yet

- No target other than Tiny Tapeout has a signed-off layout until its
  `harden` job is green; STATUS.md says so per target.
- The frame stage of Caravel and Openframe follows the upstream configs
  translated to LibreLane 3 names; it has not been run before this change.
  Neither upstream precheck (Caravel's mpw_precheck, the Openframe checks) is
  run here.
- Pad timing: input and output delays are 20% of the period at every target,
  not values from a pad datasheet.
