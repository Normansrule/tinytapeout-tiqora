<div align="center">

# Tiqora-Serial — hardware timestamps and cycle-exact triggers over USB serial, no CPU

**Tiny Tapeout 1 × 2 tiles · SkyWater sky130 · Apache 2.0 · maintained by [@Normansrule](https://github.com/Normansrule)**

[**Open the website ▶**](https://normansrule.github.io/tinytapeout-tiqora/) · [**Quick start**](#quick-start) · [**Status**](#status) · [**How you talk to it**](#how-you-talk-to-it)

<img src="docs/images/hero.svg" width="100%" alt="Tiqora-Serial: hardware timestamps and cycle-exact triggers over USB serial, no CPU. Beside the name, the 1 × 2 tile die with every module packed by its measured cell area and coloured by category, and the TRIG0 pin rising on the recorded deadline tick.">

<sub>Banner drawn by <code>docs/tools/hero.py</code> from the measured cell area per module, the atlas categories and the recorded deadline; <code>make -C test docs</code> fails if it drifts.</sub>

</div>

Everything in this repository, explained and explorable in your browser: watch a serial session, type your own command bytes, open the chip atlas and check the evidence behind every number. No install, works on a phone.

![A ping and a register write recorded from the RTL: the host's bytes on RX, the host port's states, and the chip's replies on TX](docs/images/explorer/tour.gif)

<sub>Recorded, not drawn: one window of `make -C test tour`, a simulation of the submitted top module
driven only through its pins, rendered by `docs/tools/readme_media.py`.
[Still image](docs/images/explorer/tour.png) for readers with motion turned off.</sub>

<p align="center">
<a href="docs/images/cards/time.svg"><img src="docs/images/cards/time.svg" width="49%" alt="Triggers on the exact tick: TRIG0 rises on exactly the tick written over serial, however busy the host is."></a> <a href="docs/images/cards/serial.svg"><img src="docs/images/cards/serial.svg" width="49%" alt="Driven over USB serial: Commands at 115,200 baud: a ping answers 5A 01, a register write answers 06."></a><br>
<a href="docs/images/cards/die.svg"><img src="docs/images/cards/die.svg" width="49%" alt="Two tiles, 140 €: 21,322 µm² of standard cells, 59% of the 1 × 2 die, measured with Yosys 0.33 before placement."></a> <a href="docs/images/cards/evidence.svg"><img src="docs/images/cards/evidence.svg" width="49%" alt="Evidence on every number: Each result says measured, experimental, failed or not done, with the command and version behind it."></a>
</p>

<sub>Feature cards drawn by `docs/tools/cards.py` from the recorded deadline, the recorded serial session, the measured area and `docs/progress.json`; every number on them is quoted from this README, and `make -C test docs` fails if one drifts. They follow your light or dark setting.</sub>

<details><summary><b>Key features, as text</b></summary>

- **Timestamps in hardware.** Edges on eight inputs are stamped with the 32-bit timebase, to the
  20 ns clock, and queued until the host reads them.
- **Triggers on the exact tick.** Three deadline outputs rise on the programmed tick, however
  busy the host is.
- **No processor to program.** Six-byte commands over 115,200 baud serial; a Python library and
  command line (`sw/tpctl.py`) do the talking.
- **Same timing unit as Tiqora**, checked byte for byte by `make -C test shared`.
- **Evidence on every number**: measured (with command and version), experimental, failed or not
  done yet.
- **An explorer you can open offline**: recorded tours, a protocol lab, a lab where you fire your
  own deadline, and a zoom from a grain of salt down to one flip-flop.

</details>

> **Tiqora-Serial was called TinyPulse-Serial until October 2026.** The serial protocol,
> register map and pin functions are unchanged.

> **Looking for the programmable microcontroller?** That is the main Tiqora project:
> [tiqora-skywater130](https://github.com/Normansrule/tiqora-skywater130), a RISC-V
> microcontroller you program in C, over USB serial or from flash, in 3 × 2 tiles (420 €).
> This repository, **tinytapeout-tiqora**, is its low-cost sibling: the same timing hardware
> with no CPU, driven by your computer, in 1 × 2 tiles (140 €).

The timestamping and trigger logic here is the same verified RTL (register-transfer level: the
hardware description a chip is built from) as the microcontroller's timing unit, byte for byte.
Instead of a RISC-V core running your program, a host computer sends it commands over a serial
port, through the demo board's USB (Universal Serial Bus) bridge. Use this one when the thinking happens on a PC, a Raspberry Pi or an
existing microcontroller, and you only need precise timing from the chip. Use the
microcontroller when the chip should run your code on its own.

It exists as tested RTL and a clean layout, not yet as a chip. At 1 × 2, the size it submits, the
Tiny Tapeout GDS, pre-flight and gate-level workflows pass, and the routed layout meets setup and
hold timing at 50 MHz at all nine corners, +5.95 ns at the slowest (GitHub run 51706004613, branch v34-timing).

### Your first five minutes

1. **Fire a deadline of your own** on the [overview](https://normansrule.github.io/tinytapeout-tiqora/#dl-h): choose a tick and watch TRIG0 land on it, computed from the recorded tour.
2. **Open the logic** [one level down](https://normansrule.github.io/tinytapeout-tiqora/#sc-h): step the deadline channel clock by clock, then choose any part of the drawing to light its wires and read its line of RTL.
3. **Type your own command bytes** in the [tours](https://normansrule.github.io/tinytapeout-tiqora/tours.html) and see the serial frames and the chip's reply, or go straight to the [Quick start](#quick-start) with a board.

### Explore it

| Page | What you can do there |
|---|---|
| [**Overview**](https://normansrule.github.io/tinytapeout-tiqora/index.html) | fire a deadline of your own; scroll from a grain of salt down to one flip-flop; what goes in, what happens inside, what comes out, what is proven |
| [**Tours**](https://normansrule.github.io/tinytapeout-tiqora/tours.html) | six sequences recorded from the RTL, with play, step, scrub and captions; type your own command bytes and see the 8N1 frames and the reply |
| [**Chip atlas**](https://normansrule.github.io/tinytapeout-tiqora/atlas.html) | every block from the elaborated RTL: ports, legal values, behaviour, tests, connections you can follow |
| [**Physical design**](https://normansrule.github.io/tinytapeout-tiqora/physical.html) | measured cell area per block against the 1 × 2 die, and the routed 1 × 2 layout with its sign-off numbers; zoom into every wire and send a clock edge down the real clock tree |
| [**Inside a gate**](https://normansrule.github.io/tinytapeout-tiqora/views.html) | one design at four depths, linked: the RTL, the sky130 gates synthesis made from it, any gate as transistors you can switch, and its layout; plus the serial receiver's state machine. Every view is checked against the next ([notes](docs/views/NOTES.md)) |
| [**Evidence**](https://normansrule.github.io/tinytapeout-tiqora/evidence.html) | the ladder from RTL tests to silicon, with the command behind every rung |
| [**Design review**](https://normansrule.github.io/tinytapeout-tiqora/review.html) | the whole chip as a slide deck in the order a tape-out course reviews one: motivation, area, timing, the tape-out and FPGA flows, the bring-up ladder, the verification plan, risks; arrow keys, O for the overview, S for the speaker view with notes and a clock, P to print |
| [**Verification plan**](docs/VPLAN.md) | every feature against every way it is checked (simulation, formal, gate level, FPGA, bring-up), each name looked up in the real Makefiles, proofs and tests on every build; gaps are named with their reason |

The same pages are in `docs/site/` and open from a clone with no network.
The links above are the GitHub Pages copy, published by `.github/workflows/pages.yaml` on every push to
`main`; should it ever be down, the same pages open [through htmlpreview](https://htmlpreview.github.io/?https://github.com/Normansrule/tinytapeout-tiqora/blob/main/docs/site/index.html).

![The overview's opening shot: Tiqora-Serial's name above its real routed layout, tilted in perspective and settling flat as you scroll](docs/images/explorer/site-hero.jpg)

| Fire a deadline | The zoom's last view |
|---|---|
| ![The overview's deadline lab: TRIG0 rises on the chosen tick, computed from the recorded tour](docs/images/explorer/site-deadline.png) | ![The die zoom on one sky130 D flip-flop: diffusion, polysilicon, local interconnect, contacts and metal 1 as translucent colour on black](docs/images/explorer/site-zoom.png) |

![The tour player: controls, caption and the recorded waveform](docs/images/explorer/site-tours.png)

<sub>Photographed from the built pages by `docs/tools/site_shots.py`: the opening shot a little way into its scroll, the rest with reduced motion on.</sub>

![What enters Tiqora-Serial, what happens inside, what comes out](docs/images/explorer/flow.svg)

**Contents:** [Status](#status) · [What it looks like](#what-it-looks-like) · [Run it on an FPGA today: Digilent Basys 3](#run-it-on-an-fpga-today-digilent-basys-3) · [Quick start](#quick-start) · [How you talk to it](#how-you-talk-to-it) · [Pin map](#pin-map) · [Serial protocol](#serial-protocol) · [Register map](#register-map) · [Host software](#host-software) · [Verification](#verification) · [Area](#area) · [Running the checks](#running-the-checks) · [Design](#design) · [Repository](#repository) · [Maintainer](#maintainer)

## Status

Where the Tiny Tapeout tile stands on the way to silicon. Each rung needs the one before it.

| Stage | State | Evidence |
|---|---|---|
| RTL tested | ✅ done | 158 checks in 10 suites (the recorded tour, 13/13, included), 0 failures, and 12 cocotb tests from the pins (`make -C test sim`; main 349bd5e, 2027-01-02). At main 168fc84 (2026-10-27) it was 62 checks, the tour and 5 cocotb tests |
| Formally checked | ✅ done | 13 proofs. 6 bounded 8 clocks from reset then 4-induction: timebase, deadline comparator (armed and free-running), event queue, capture lanes (plain and with the glitch filter). 6 by Yosys SAT temporal induction for the host port: the UART transmitter (8N1 frames exactly, and its idle timer ticking every 16 bit times after the last received byte, at the chip's divisor and a small one), the receiver against a ghost sender (every good frame delivered once with its byte, a bad stop bit dropped and its false restart rejected; two divisors), and the command protocol against a reference (one register access per complete command, exactly the documented reply bytes, and a cut command dropped after exactly 2^TOW silent bit times, against the transmitter's idle-timer contract that its own proof covers; at the chip's TOW = 11 and at TOW = 5 with a 3-clock bit). 1 for the host software: `tpctl`'s wave meter run symbolically with z3, equal to its reference for every 27-bit timestamp over all 262,143 event sequences of up to 8 events. 39 of 39 RTL mutants and 6 of 6 wave-meter mutants caught, each by a failing proof (`make -C test formal formal-mutants`; v29-frame-timeout-small, 2026-12-20, Yosys 0.33, z3 4.8.12, Python z3 4.8.12) |
| Synthesized | ✅ done | 21,322 µm², 458 flip-flops, 59% of the 1 × 2 die (`make -C test area`, Yosys 0.33, main 168fc84, 2026-10-27, with the cells this design's flow excludes (src/synth_exclude.cells) removed) |
| Placed and routed | ✅ done | 1 × 2: `gds` and `gl_test` pass (GitHub run 40427835877); GitHub run 40624495043: DRC 0, LVS 0, antenna 0, 82% utilisation |
| Timing checked | ✅ met at every corner | GitHub run 51706004613 (branch v34-timing 1511510, 2026-12-25, LibreLane 3.0.14, open_pdks 8afc8346; tt-gds-action ttsky26d), 1 × 2: setup met at all nine corners at 50 MHz: +10.79 ns at the typical corner (nom_tt_025C_1v80), +6.20 ns at nominal slow (nom_ss_100C_1v60), +5.95 ns at the slowest (max_ss_100C_1v60), so about 71 MHz at the slowest corner (estimate from the slack); hold met everywhere (+0.085 ns worst); 0 slew, capacitance and fanout violations at all nine corners. The setup-repair margins of 8.0 / 6.0 ns (src/config.json) raised the slowest corner from +2.087 ns (GitHub run 51105383717, v31-modes 38a8f3f) at +1.0 point of utilisation |
| Submitted, fabricated, measured | ⬜ not yet | the Tiny Tapeout pre-flight passes at 1 × 2 (GitHub run 40427835877); submitting is the owner's step |
| FPGA board | ⬜ not yet | the Basys 3 design passes in simulation, 7 checks; nothing has run on a board |

**[Preliminary datasheet](docs/DATASHEET.md)**: pins, registers, serial protocol, timing, limitations and status on one page, generated from the RTL, `info.yaml` and `docs/progress.json` by `docs/tools/datasheet.py`. Every number is labelled measured (version, command), by design (RTL file) or estimate, and `make -C test docs` fails if a claim stops matching the test or RTL line behind it.

<!-- progress:begin (generated by docs/tools/progress.py from docs/progress.json; do not edit) -->

### Progress

Where Tiqora-Serial stands on the way to silicon. Every ✅ and 🔄 below names the version and the command that measured it; re-run the command to check it.

| Milestone | Progress | Step | State | Evidence or next step |
|---|---|---|---|---|
| **FPGA simulation** | `██████████` 2/2 | RTL suites on the serial host port | ✅ | 158 checks and 12 cocotb tests pass; measured (main 349bd5e, 2027-01-02, `make -C test sim`) |
|  |  | whole Basys 3 design in simulation | ✅ | 7 checks; measured (main 168fc84, 2026-10-27, `make -C fpga/basys3 sim`) |
| **Basys 3 board** | `██████░░░░` 3/5 | bitstream from the open flow | ✅ | Yosys + nextpnr-xilinx + prjxray bitstream; clk50 123.89 MHz, PASS at 50 MHz; measured (v23, 2026-12-12, `make -C fpga/basys3 bit-open`) |
|  |  | bitstream netlist at the board pins | ✅ | 7/7, the board bench on the synthesized netlist (Yosys 0.71); measured (v24, 2026-12-13, `make -C fpga/basys3 netlist`) |
|  |  | board qualification checker | ✅ | tpctl qualify self-test 12/12, each failure naming its likely cause, and the unmodified checker passing on the RTL through the pins, with and without the loopback jumper; measured (v27, 2026-12-18, `make -C test qualify`) |
|  |  | Vivado bitstream | ⬜ | next: make bit in fpga/basys3 on a machine with Vivado |
|  |  | running on a real board | ⬜ | next: load build/open/tiqora_serial_basys3.bit and run python3 sw/tpctl.py -p PORT qualify; it writes qualify_report.md |
| **Tiny Tapeout GDS and pre-flight** | `██████████` 3/3 | cell area after synthesis, before placement | ✅ | 21,322 µm², 458 flip-flops: 59% of 1x2, with the cells this design's flow excludes (src/synth_exclude.cells) removed; measured (main 168fc84, Yosys 0.33, 2026-10-27, `make -C test area`) |
|  |  | place and route at 1x2 | ✅ | clean GDS: DRC 0, LVS 0, antenna 0, 82% utilisation; measured (src/ as on main 168fc84, LibreLane 3.0.14, open_pdks 8afc8346, `GitHub run 40624495043: gds and gl_test`) |
|  |  | Tiny Tapeout pre-flight | ✅ | pass; measured (main 168fc84, `GitHub run 40427835877: precheck`) |
| **sky130 timing** | `██████████` 2/2 | signoff timing after routing | ✅ | setup met at all nine corners at 50 MHz: +10.79 ns at the typical corner (nom_tt_025C_1v80), +6.20 ns at nominal slow (nom_ss_100C_1v60), +5.95 ns at the slowest (max_ss_100C_1v60), so about 71 MHz at the slowest corner (estimate from the slack); hold met everywhere (+0.085 ns worst); 0 slew, capacitance and fanout violations at all nine corners. The setup-repair margins of 8.0 / 6.0 ns (src/config.json) raised the slowest corner from +2.087 ns (GitHub run 51105383717, v31-modes 38a8f3f) at +1.0 point of utilisation; measured (branch v34-timing 1511510, 2026-12-25, LibreLane 3.0.14, open_pdks 8afc8346, `GitHub run 51706004613: gds, signoff timing per corner`) |
|  |  | tape-out margin audit at every corner | ✅ | 7/7 gates: setup +5.951 ns at max_ss_100C_1v60, hold +0.085 ns at min_ff_n40C_1v95, DRC/LVS/antenna 0, max slew/cap/fanout 0 at all nine corners, 85.6% utilisation. v31-modes 38a8f3f with the default setup margins: setup +2.087 ns, 84.6% (GitHub run 51105383717); v29 had 20/8/8 slow-corner slew violations (GitHub run 50592784197), fixed by fewer hold buffers after CTS (margin 0.09 ns), a second post-route design repair, then a post-route hold repair (margin 0.1 ns); measured (branch v34-timing 1511510, 2026-12-25, LibreLane 3.0.14, open_pdks 8afc8346, `GitHub run 51706004613: gds, python3 syn/signoff_audit.py runs/wokwi`) |
| **Silicon** | `░░░░░░░░░░` 0/2 | shuttle submission | ⬜ | next: after a clean GDS and pre-flight |
|  |  | first chip tested | ⬜ | next: after the shuttle returns |

✅ done · 🔄 in progress · ⬜ not started · ⛔ blocked. Only measured results count as done.

<!-- progress:end -->

## What it looks like

**Watch it run.** Every recorded tour also plays as an animation: a cursor sweeps the window
from caption to caption and uncovers the waveform the simulation wrote. This one is the whole
serial session; the others sit next to the part of this README they show
([Serial protocol](#serial-protocol) and [Register map](#register-map)).

![Recorded from the RTL: the whole serial session, every byte each way, the host port's states, TRIG0 and EVT](docs/images/motion/overview.svg)

<sub>Recorded from `make -C test tour` and drawn by `docs/tools/motion.py`. [Step through it](https://normansrule.github.io/tinytapeout-tiqora/tours.html#seq=overview). With reduced motion on, it is a still of the whole window.</sub>

**From the board to the silicon.** The chip would arrive in a QFN package on a carrier board that
plugs into the demo board; inside, every project on the shuttle shares one die behind a
multiplexer, and Tiqora-Serial is one 1 × 2 block of tiles on it:

![From the demo board to Tiqora-Serial's tiles on the die](docs/images/board_to_silicon.svg)

<sub>A drawing, not to scale. The same journey with real dimensions follows.</sub>

**On the Tiny Tapeout chip, in millimetres.** The QFN-64 package is 9.00 mm square. The die
inside is 3.588 × 5.188 mm: 44 GPIO pads and 23 power, ground, corner and reset pads around a
3.167 × 4.767 mm user area, which holds 480 tile slots of 161.00 × 111.52 µm on a 173.88 µm
pitch. Tiqora-Serial is one 1 × 2 block of them, 161.00 × 225.76 µm (0.161 × 0.226 mm,
0.036 mm²), 0.24% of the user area:

![To scale, in mm and µm: the QFN-64 package, the 3.588 × 5.188 mm die with its pad ring and 480 tile slots, the tile grid around Tiqora-Serial, and its 161.00 × 225.76 µm block](docs/images/tt_floorplan.svg)

<sub>Drawn by `docs/tools/tt_floorplan.py` from the sources, each pinned to a commit in
`docs/tools/tt_chip.json`: the die and pads from efabless/caravel's openframe layout
(`caravel_openframe.mag`, `chip_io_openframe.mag`), the tile grid computed from tt-multiplexer's
`cfg/sky130.yaml` and checked by `make docs` against all 12 sizes in tt-support-tools'
`tile_sizes.yaml`, and the block from the routed run's `design__die__bbox` (GitHub run
44042025811). Tiny Tapeout assigns the slot at tape-out, so the one shown is an example; the
die's position in the package is not published, so it is drawn centred.
[Step through it](https://normansrule.github.io/tinytapeout-tiqora/physical.html#on-the-chip).</sub>

**Where the area goes, to scale.** Each block's measured cell area from synthesis, laid out in
the real 161.00 × 225.76 µm die outline. A treemap of measured numbers, not a placement:

![Treemap of each block's synthesized cell area inside the 1x2 die outline](docs/images/explorer/area_treemap.svg)

**The real layout, routed.** Every cell where the placer put it and every wire the router drew,
from a local LibreLane 3.0.14 run of the 1x2 configuration: `docs/tools/routed_map.py` reads the
run's DEF into `docs/site/data/routed.json` and `docs/tools/routed_render.py` draws it. Only the
colours are chosen: each metal layer has its own, and where layers cross they add.

![The routed 1x2 layout of Tiqora-Serial: standard-cell rows under a dense mesh of metal wiring, each metal layer a different colour](docs/images/routed.jpg)

**A clock edge, travelling.** The same layout dimmed, with the clock tree lit in the order an edge
reaches it: from the `clk` pin through 4 levels of clock buffers to all 458 flip-flops, which flash.

![The clock tree of the routed layout lighting up level by level from the clk pin until every flip-flop flashes](docs/images/routed_clock.gif)

<sub>[Still image](docs/images/routed_clock.png) for readers with motion turned off. [Explore it on the website](https://normansrule.github.io/tinytapeout-tiqora/physical.html#routed-h): zoom, pan, turn layers on and off, and send the edge yourself.</sub>

**An illustration, not a placement.** Every real sky130 cell of the synthesized design, drawn
with its real geometry but packed into rows block by block by a simple script
(`docs/tools/layout_preview.py`). The zoom animation (`docs/images/zoom.webp`,
`docs/tools/zoom_animation.py`) is drawn from the same illustration:

![Illustration: Tiqora-Serial's real sky130 cells packed into rows block by block, not a placement](docs/images/layout_blocks.png)

**One flip-flop, taken apart.** The design's 458 flip-flops are this cell. Its real manufacturing
layers separate and rejoin:

![One sky130 D flip-flop exploded into its manufacturing layers](docs/images/flipflop_exploded.svg)

The routed 1 × 2 layout is shown with its sign-off numbers on the
[Physical design page](docs/site/physical.html).

## Run it on an FPGA today: Digilent Basys 3

The same RTL runs on a [Digilent Basys 3](fpga/basys3/README.md) (Artix-7) with nothing attached.
The board's USB port is the host link, so `sw/tpctl.py` works unchanged; the buttons are capture
inputs and the LEDs show the triggers and the event queue. `make sim` in `fpga/basys3` checks the
whole board design first (7 of 7), and `make bit && make prog` loads it with Vivado. Without Vivado,
`make bit-open` builds the bitstream with Yosys, nextpnr-xilinx and prjxray; then
`python3 sw/tpctl.py -p PORT qualify` checks the board and writes `qualify_report.md`
([how](fpga/basys3/README.md#qualify-your-board-in-one-command)).

![A simulated Basys 3 talking to a PC: ping, two TIME reads, a CFG write, a BTNL press read back as an event, and a pulse on TRIG0, with the bytes in hex](docs/images/explorer/fpga.gif)

<sub>**Simulated, not a real board.** `make -C fpga/basys3 record` repeats `make sim`, the whole
board design in Icarus Verilog driven the way a PC drives it at the real 115,200 baud;
`fpga/basys3/rec_basys3.sv` writes down the LEDs, the 7-segment display, the buttons and the
serial bytes, and `docs/tools/fpga_media.py` draws them. Nothing has run on a real Basys 3 yet.
[Still image](docs/images/explorer/fpga.png) for readers with motion turned off.</sub>

## Quick start

```bash
pip install pyserial
cd sw
python3 tpctl.py --port /dev/ttyACM0 ping
python3 examples/01_hello.py /dev/ttyACM0
```

```python
from tpctl import Tiqora

tp = Tiqora("/dev/ttyACM0")
tp.configure_capture(enable=0xFF)              # timestamp all 8 inputs
tp.set_pulse_width(tp.ticks(1e-6))             # 1 us trigger pulses

tp.arm(channel=0, at=tp.time() + tp.ticks(0.010))   # fire in exactly 10 ms

for ev in tp.events():                          # stream timestamps
    print(ev)
```

Wiring, voltages and bring-up order: **[docs/HOOKUP.md](docs/HOOKUP.md)**.

---

## How you talk to it

The serial port uses the **Tiny Tapeout recommended UART pins**: RX on
`ui_in[3]`, TX on `uo_out[4]`. On the Tiny Tapeout demo board, the onboard
RP2040 bridges those pins to the board's USB-C port. Plug the demo board
into a computer and a serial port appears — no adapter, no wiring.

That is exactly how an ESP32 devkit works. The ESP32 has no USB transceiver
either; the devkit carries a USB-to-UART bridge wired to its serial pins.

Off the demo board, any 3.3 V USB-to-UART adapter works (CP2102, CH340,
FT232). Three wires:

```
   USB-UART adapter              Tiqora-Serial
   ----------------              -------------
   TXD  ──────────────────────►  ui_in[3]   RX
   RXD  ◄──────────────────────  uo_out[4]  TX
   GND  ───────────────────────  GND
```

**Use a 3.3 V adapter.** Tiny Tapeout I/O expects 3.3 V logic. A 5 V
adapter can damage the chip.

Serial settings: **8N1, no flow control, 115200 baud** at a 50 MHz tile
clock. The baud rate is `clk_hz / 434`, fixed in silicon, so a 25 MHz tile
clock gives 57,600 baud.

---

## Blueprint: the whole design on one sheet

[![Tiqora-Serial drawn as a blueprint: every block with its measured area and flip-flops, every bus with its width, the Tiny Tapeout pins around the top level, and the cell area packed to scale inside the die outline](docs/images/blueprint.svg)](docs/images/blueprint.svg)

<sub>Drawn, never hand-edited, by `docs/tools/blueprint.py` from `docs/site/data/atlas.json`, which
`docs/tools/atlas.py` builds from Yosys elaborating the submitted RTL. Areas are measured
(Yosys 0.33, sky130_fd_sc_hd typical corner, per module before placement); view A is to scale, the
schematics are not. `make -C test docs` checks that every block, net and number on the sheet matches the
atlas, that no wire crosses a box, and that eight broken copies are caught (`blueprint.py --mutants`).
[Open the interactive sheet](https://normansrule.github.io/tinytapeout-tiqora/blueprint.html): Tab or click a block for its ports, connections and tests;
Enter on a block with a balloon jumps to its detail. `make -C test blueprint` also drives that page in a browser.</sub>

## Design review: tape-out, bring-up, FPGA

| The tape-out flow | Where the area goes | The bring-up ladder |
|---|---|---|
| [![The tape-out flow slide: every step from RTL to first silicon, each marked done or not yet with the run that measured it](docs/images/explorer/review-flow.png)](https://normansrule.github.io/tinytapeout-tiqora/review.html) | [![The area slide: the total, every block biggest first, and a look inside the biggest](docs/images/explorer/review-area.png)](https://normansrule.github.io/tinytapeout-tiqora/review.html) | [![The bring-up ladder slide: each rung, what it observes and what passing proves](docs/images/explorer/review-ladder.png)](https://normansrule.github.io/tinytapeout-tiqora/review.html) |
| **The verification plan** | **The speaker view (S)** | |
| [![The verification-plan slide: every feature against simulation, formal, gate level, FPGA and bring-up, each cell naming its real checks and how many deliberate breaks they catch, gaps hatched with their reason](docs/images/explorer/review-matrix.png)](docs/VPLAN.md) | [![The speaker view: the current slide large, the next one small, the notes for this slide, a talk clock, a slide clock and the pace against the planned length](docs/images/explorer/review-speaker.png)](https://normansrule.github.io/tinytapeout-tiqora/review.html) | |

<sub>[Open the deck](https://normansrule.github.io/tinytapeout-tiqora/review.html): one self-contained page, 16:9 slides, prints one slide per page.
Generated by `docs/tools/review.py` from `docs/review.json`, `docs/progress.json`, `docs/datasheet.json`, the atlas and `info.yaml`:
every number on a slide is a measurement with its version and command, a design fact with the file that states it, or an estimate with its basis,
and `make -C test docs` fails if a slide states a number its source does not (`review.py --mutants` breaks the deck on purpose to show it does).
The bring-up ladder is real code: `tpctl.py qualify` from any computer climbs link, clock, step and train, and names the likely cause of the first that fails. Pictures by `docs/tools/site_shots.py`.</sub>

## Pin map

**Every pin, where it really is.** All 43 pins sit on metal 4 along the tile's top edge, at the
exact positions from Tiny Tapeout's 1 × 2 template; the band names each one:

![All 43 pins of the 1x2 tile at their real positions](docs/images/pin_map.svg)

**What each pin connects to:**

![Every Tiqora-Serial pin wired to the device it connects to](docs/images/connections.svg)


| Pin | Name | Dir | Function |
|---|---|---|---|
| `ui[0]` | CAP0 | in | Capture channel 0 |
| `ui[1]` | CAP1 | in | Capture channel 1 |
| `ui[2]` | CAP2 | in | Capture channel 2 |
| **`ui[3]`** | **RX** | **in** | **Serial from host — dedicated** |
| `ui[4]` | CAP3 | in | Capture channel 3 |
| `ui[5]` | CAP4 | in | Capture channel 4 |
| `ui[6]` | CAP5 | in | Capture channel 5 |
| `ui[7]` | CAP6 | in | Capture channel 6 |
| `uo[0]` | TRIG0 | out | Deadline trigger 0 |
| `uo[1]` | TRIG1 | out | Deadline trigger 1 |
| `uo[2]` | TRIG2 | out | Deadline trigger 2 |
| `uo[3]` | EVT | out | Event queue not empty |
| **`uo[4]`** | **TX** | **out** | **Serial to host — dedicated** |
| `uo[5]` | OVF | out | Event queue overflowed, sticky |
| `uo[6]` | HB | out | Heartbeat, timebase bit 23 (about 3 Hz at 50 MHz) |
| `uo[7]` | EVTP | out | One-clock pulse per captured event |
| `uio[0]` | CAP7 | in | Capture channel 7 |
| `uio[1]` | ACT | out | Serial activity — put an LED on it |
| `uio[4:2]` | EVCH | out | Channel of the event at the head of the queue |
| `uio[5]` | EVED | out | Edge of that event, 1 = rising |
| `uio[7:6]` | EVQ | out | Number of events queued |

The capture channels skip `ui[3]` because that pin is the serial input, so
channel numbers and physical pins don't line up above channel 2. CAP7 lives
on the bidirectional bank.

`EVCH`, `EVED` and `EVQ` cost nothing — they are signals the chip already
computes — and they let a logic analyser watch events arrive without the
host having to poll.

---

## Serial protocol

Least significant byte first throughout.

| Host sends | Chip replies | Meaning |
|---|---|---|
| `01 aa d0 d1 d2 d3` | `06` | Write the 32-bit value `d3d2d1d0` to register `aa` |
| `02 aa` | `d0 d1 d2 d3` | Read register `aa` |
| `03` | `5A 01` | Ping: magic byte, protocol version |
| anything else | `15` | Not acknowledged |

The chip is full duplex and begins replying as soon as it has sampled your
last stop bit, so your receiver must be listening independently of your
transmitter. Every hardware USB-UART adapter already works that way.

**A ping, then a register write**, byte by byte on the pins:

![Recorded from the RTL: the host sends a ping and a six-byte write; the chip answers 5A 01, then 06](docs/images/motion/host-protocol.svg)

<sub>Recorded from `make -C test tour` and drawn by `docs/tools/motion.py`. [Step through it](https://normansrule.github.io/tinytapeout-tiqora/tours.html#seq=host-protocol). With reduced motion on, it is a still of the whole window.</sub>

**A read.** Two bytes in, four bytes out, least significant first; the value is the timebase on the clock the port touched the register:

![Recorded from the RTL: a two-byte TIME read and its four-byte answer](docs/images/motion/read-time.svg)

<sub>Recorded from `make -C test tour` and drawn by `docs/tools/motion.py`. [Step through it](https://normansrule.github.io/tinytapeout-tiqora/tours.html#seq=read-time). With reduced motion on, it is a still of the whole window.</sub>

**Wrong bytes.** An unknown command gets `15`; a command cut off part way gets nothing, swallows the next one, and only reset recovers:

![Recorded from the RTL: an unknown command NAKed, a truncated command swallowing the next, then reset](docs/images/motion/errors.svg)

<sub>Recorded from `make -C test tour` and drawn by `docs/tools/motion.py`. [Step through it](https://normansrule.github.io/tinytapeout-tiqora/tours.html#seq=errors). With reduced motion on, it is a still of the whole window.</sub>

## Register map

Same map as the full chip. `aa` is the offset.

| `aa` | Name | R/W | Contents |
|---|---|---|---|
| 0 | TIME | R | Current 32-bit timebase |
| 1 | EVENT | R | Oldest queued event. **Reading pops it.** |
| 2 | STAT | R | Status word (bit 6 overflow is sticky until reset; bit 7 reads 0) |
| 3 | CFG | W | Capture enable and edge selection |
| 4 | CMP0 | W | Arm trigger 0 at this timebase value |
| 5 | CMP1 | W | Arm trigger 1 at this timebase value |
| 7 | PW | W | Trigger pulse width in ticks |
| 8 | ADJ | W | Step the timebase by a signed amount |
| 9 | RATE | W | Fractional rate trim |
| 10 | PULSE | W | Fire the trigger channels in bits 2:0 now |

Trigger 2 has no register alias; in this build it is reachable only by
`PULSE`. Bit layouts for EVENT, STAT, CFG and RATE are identical to the full
chip — see its README.

---

**A deadline over serial.** Write `CMP0` and `TRIG0` rises on exactly that tick, with nothing on the wire:

![Recorded from the RTL: CMP0 written over serial, then TRIG0 rises on exactly the written tick](docs/images/motion/deadline.svg)

<sub>Recorded from `make -C test tour` and drawn by `docs/tools/motion.py`. [Step through it](https://normansrule.github.io/tinytapeout-tiqora/tours.html#seq=deadline). With reduced motion on, it is a still of the whole window.</sub>

**And inside the timing unit, the logic itself.** The same recording, one level down: deadline
channel 0 of `src/sync/sync_compare.sv` drawn as gates and registers, every wire lit by the value
the testbench read inside the RTL on that clock. The channel stores the deadline minus one, a
subtractor compares it with the timebase every clock, and `fire` rises one clock early because the
pin comes out of a register: so the pin rises on the deadline itself.

![Recorded from the RTL: deadline channel 0 drawn as logic, lit clock by clock, from arming to the trigger pin rising on exactly the deadline tick](docs/images/schematic_deadline.svg)

<sub>Probed inside `sync_compare` by `test/tb_tour.sv` during `make -C test tour`; `docs/tools/schematic.py` checks every clock against the RTL's equations before drawing it. [Step through it on the website](https://normansrule.github.io/tinytapeout-tiqora/#sc-h): play, pause, or use the arrow keys.</sub>

**A deadline, step by step**, as the same recording tells it:

<!-- steps:begin (generated by docs/tools/cards.py from docs/site/data/schematic.json; do not edit) -->

| Step | Tick | What the recording shows |
|---|---:|---|
| **Arm** | 94,217 | Channel 0 is armed for tick 111,242 by a CMP0 write over serial: arm_time carries it and arm_we is high. The -1 makes 111,241, and the multiplexer steers it into the deadline register at this clock edge. reached is already 1, against the register's reset value, but armed is 0, so the AND gate holds fire low. |
| **Count** | 94,218 | The register holds 111,241 and armed is 1. now - (deadline - 1) = -17,023: negative, so reached is 0. From here the same subtraction runs on every clock, and nothing outside the timing unit takes part. |
| **Reached** | 111,241 | now = 111,241 = deadline - 1. The difference is 0, so reached rises, and with armed at 1 the AND gate raises fire. Nothing has moved yet: fire is a wire, and the clock edge has not come. |
| **Fire** | 111,242 | The clock edge. The counter loads pw = 8 and armed clears. The counter is not zero, so TRIG0 on uo_out[0] goes high on this clock, when now = 111,242: the deadline exactly, 0 ticks late. |
| **Pulse ends** | 111,250 | The counter reaches 0 and TRIG0 falls: a pulse of exactly 8 clocks. reached stays 1, since the deadline is now in the past, but armed is 0, so nothing fires again. |

<!-- steps:end -->

**An edge, queued and read.** A capture pin's edge becomes a timestamped event at once; a serial read pops it:

![Recorded from the RTL: an edge on CAP0 queued as an event, then popped by a serial read](docs/images/motion/event.svg)

<sub>Recorded from `make -C test tour` and drawn by `docs/tools/motion.py`. [Step through it](https://normansrule.github.io/tinytapeout-tiqora/tours.html#seq=event). With reduced motion on, it is a still of the whole window.</sub>

## Host software

`sw/tpctl.py` is both a library and a command-line tool. It has no
dependencies beyond `pyserial`, and its protocol encoding is covered by a
self-test that runs with no hardware at all:

```bash
python3 sw/tpctl.py selftest          # 31 checks, no chip needed
```

### Command line

```bash
tpctl.py -p PORT ping                 # check the link
tpctl.py -p PORT time                 # read the timebase
tpctl.py -p PORT status               # decoded status word
tpctl.py -p PORT capture 0xFF         # enable all capture channels
tpctl.py -p PORT arm 0 0.010          # fire trigger 0 in 10 ms
tpctl.py -p PORT pulse 0b101          # fire triggers 0 and 2 now
tpctl.py -p PORT drain                # print queued events
tpctl.py -p PORT watch                # stream events until Ctrl-C
tpctl.py -p PORT freq 0               # frequency and duty cycle on CAP0, to the tick
tpctl.py -p PORT train 0 20 5         # 5 pulses on TRIG0 at 20 Hz, each on an exact tick
tpctl.py -p PORT qualify              # board check: link, clock, ADJ step, pulse train; writes qualify_report.md
tpctl.py -p PORT qualify --loopback   # and loop: TRIG0 jumpered to CAP0, the chip times its own pulses
tpctl.py -p PORT read 2               # raw register read
tpctl.py -p PORT write 7 0x40         # raw register write
```

Add `--clock 25000000 --baud 57600` if you run the tile at another clock.

### Library

| Call | Does |
|---|---|
| `ping()` | Check the link, return the protocol version |
| `time()` | Current timebase in ticks |
| `ticks(seconds)` | Convert seconds to ticks at the configured clock |
| `configure_capture(enable, falling, both_edges)` | Which pins capture, and on which edge |
| `status()` | Decoded `Status`: queue depth, overflow, armed mask, live pin levels |
| `pop()` / `drain()` / `events()` | One event, all queued events, or a stream |
| `measure_wave(channel, periods)` | Frequency, duty cycle and period spread of a square wave on one pin, from the chip's timestamps: exact to the tick, or `LostEdge` if the serial link cannot keep up (edges about 1 ms apart or more at 115200 baud; `wave_from_events()` does the same for events you already have) |
| `set_pulse_width(ticks)` | Trigger pulse width |
| `arm(channel, at)` | Fire a trigger on an exact timebase value |
| `pulse(mask)` | Fire trigger channels immediately |
| `pulse_train(channel, period, n, width=None)` | `n` trigger pulses exactly `period` ticks apart, each armed on its timebase tick; refuses (`ValueError`) a period the serial link cannot keep up with, and raises `TiqoraError` rather than fire late. `min_train_period()` gives that limit (about 2.2 ms at 115200 baud: 25 bytes of 10 bits, estimate from the byte count; add `host_latency` for your USB adapter) |
| `step(delta_ticks)` | Jump the clock. Coarse; use once. |
| `trim(ppm)` | Slew the clock. Never makes a timestamp go backwards. |

`Event` decodes to `software`, `channel`, `rising`, `timestamp`.
`Status` decodes to `count`, `empty`, `full`, `overflow`, `armed`,
`triggers`, `levels`.

`pulse_train()` at the pins, drawn from `make -C test wave`
(`docs/tools/train_wave.py`; the target fails if the decoded serial bytes
and TRIG0 edges ever differ from `docs/images/train_trace.txt`). Each
deadline goes over the link 41,000 to 65,000 clocks before it is due, and
every edge lands exactly on it (measured):

![A host pulse train at the pins](docs/images/train_wave.svg)

`measure_wave()` the same way (`docs/tools/meter_wave.py`, from
`make -C test wave`). Each stamp minus the bench's clock count at its pin
edge is the same 12 for every edge (11 of those are the timebase's lead
over the bench's count, which starts after reset), so the host reads exact
periods however late each event reaches it. A wave too fast for the two-event queue raises
`LostEdge` instead (measured):

![The wave meter at the pins](docs/images/meter_wave.svg)

And `tpctl.py qualify --loopback` with the TRIG0-to-CAP0 jumper, the check
to run first on a new board (`docs/tools/loop_wave.py`, from
`make -C test qualify`): the chip stamps its own pulses, every stamp the
same 2 ticks after its deadline, and the periods it reads back are exactly
the ones it was asked for (measured):

![Board qualification with a loopback jumper](docs/images/loop_wave.svg)

### Worked examples

| File | What it does |
|---|---|
| `examples/01_hello.py` | Prove the link, and sanity-check the baud rate against the clock |
| `examples/02_selfcal_latency.py` | Jumper TRIG0 to CAP0 and the chip measures its own capture latency |
| `examples/03_camera_sync.py` | Shutter at a fixed rate, timestamp the strobe and an IMU line, report the skew |
| `examples/04_discipline.py` | Lock the timebase to a one-pulse-per-second reference |
| `examples/05_logger.py` | Log every event to CSV |

`02_selfcal_latency.py` is the one to run first on real hardware. It
turns the chip's constant capture latency into a number you can subtract,
which is what makes the timestamps mean something at the pin rather than
at an internal flip-flop.

---

## Verification

| Check | Result |
|---|---|
| `tb_uart.sv`, driving only the serial pins, including clock-rate trims of +0.5, -0.5 and 0 ticks per clock measured exactly | **36 / 36** |
| `tb_proto.sv`, framing errors, glitches, all 253 unknown commands, partial frames, the frame timeout (to the clock), unmapped addresses, late bytes, queue loss, reconnection, bursts, STAT bit 7 (no LATE flag here), late deadlines, reply coherence, two edges in one clock | **52 / 52** |
| `make fuzz`, random host traffic (writes, reads, pings, cut frames, cut frames left silent past the frame timeout, slow writes, random command bytes, bytes sent mid-reply) against `test/fuzz.py`'s own protocol model: every reply byte and every register access compared, about 1,000 bytes per seed; `make audit-mutants` breaks the port 4 ways for it, one of which `tb_proto` and `tb_uart` miss | **4 seeds × 5 checks** |
| `sync_model.py`, the timing unit against a Python reference model, every output on every clock, three builds, and no pin event lost without overflow | **4 / 4** |
| `make syncdiff`, the same model on the timing unit inside the chip as the UART host port drives it in `tb_uart` and `tb_proto` (`test/sync_tap.sv`), every output on every clock; Tiqora runs it on its CPU front end | **2 / 2** |
| `test.py` cocotb, through the Tiny Tapeout pin interface, including the host wave meter on a 120,000-clock wave measured exactly, a too-fast wave reported as `LostEdge`, a host pulse train landing every pulse on its exact tick, the board qualification (`tpctl.py qualify`) passing on the RTL, also with a TRIG0-to-CAP0 jumper (`--loopback`), and a cut frame dropped after the real 888,832-clock frame timeout, by the bench and by `tpctl.py`'s `resync()` | **12 / 12** |
| `tpctl.py selftest`, host protocol and the wave meter's decoder (wrap, lost edge, marks), the pulse-train limit and `resync()` past the frame timeout, with no hardware | **31 / 31** |
| `make coverage`, the same benches rebuilt with Verilator 5.020: each must pass there too, and line and toggle coverage of `src/` must stay at the measured floor. The 7 unrun lines are the tied-off Xpulse port, the LATE compare this tile leaves out, and FSM `default` arms no reset state reaches | **94.8% line, 68.0% toggle** |
| `make formal`, the timing unit proven for every input sequence (bounded 8 clocks, then 4-induction): exact counting, fire on the armed tick, pulse width, an event queue that keeps every event in order or flags overflow, a pin edge captured a constant 3 clocks later; `make formal-mutants` breaks it 16 ways | **6 / 6 proven, 16 / 16 mutants caught** |
| Verilator `-Wall` | **clean** (two documented waivers) |
| Yosys elaboration | **passes, no latches** |
| Shared sync blocks and their reference model | **byte-identical** to the main Tiqora chip, checked by `make shared` against a SHA-256 manifest kept in both repositories |
| Timing-unit speed rewrites | **proven equivalent** by `make equiv` (Yosys SAT, k-induction, and equiv_induct for the operand select): the timebase carry look-ahead, the comparator's stored deadline − 1 and the late operand select in `sync_unit` behave exactly like the plain versions they replaced; 3 mutants each caught (needs a native Yosys, so not in `make sim`) |

The serial test does everything a host would: ping, reject garbage, read the
running timebase, configure capture, capture an edge and read the event back,
fire triggers, and arm a deadline. **The deadline armed over serial fires on
the exact programmed tick** — the same cycle-exact behaviour the full chip has (exact relative
to the supplied clock; oscillator error and pad delay are separate), checked through two pins.

`tb_proto.sv` checks the port when the line or the host misbehaves (measured, verify-audits
2026-10-26, `make -C test proto`, 15 of 15 RTL mutants caught). A byte with a low stop bit is dropped, and a
glitch under half a bit is not a byte. Every command byte other than 0x01, 0x02 and 0x03 gets one
NAK. A write reaches the registers in a single clock with all 32 bits, and only after its sixth
byte. Reads of offsets 3 to 15 return 0, and writes to the unmapped offsets 6 and 11 to 15 are
acknowledged and change nothing. Only the low four address bits are decoded. A third edge into
the 2-deep event queue is dropped and raises the overflow pin and STAT bit; the two queued events
read back oldest first, and the flag stays set after the queue drains until reset. Reset recovers
a link left mid-frame: nothing of the cut frame is committed and the next ping answers. Without a
reset, 2^11 silent bit times (17.8 ms) drop the cut frame on their own, and the next command lands whole.
Tiqora's STAT bit 7 (LATE, set when a deadline fires after its tick) is not built in this chip,
because the tile did not route with it; here bit 7 always reads 0.

Two limits follow from the design and are now measured rather than assumed:

* **Wait for each reply.** Bytes that arrive while the chip is still sending are ignored, so a
  host that sends its next command early loses it. `tpctl.py` always waits.
* **A cut frame lasts until the frame timeout.** If a host stops partway through a command, the
  port drops the partial command once the line has been silent for 2^11 bit times (888,832
  clocks, 17.78 ms at 50 MHz): nothing is written, nothing is replied, and the next byte is read
  as a command. A byte
  sent sooner still counts as the cut command's next byte (a ping sent 30 bit times after a cut
  write is taken as its fifth byte). So after a host-side timeout, or before talking to a link in
  an unknown state, stay silent for longer than that before the next command: `tpctl.py`'s
  `resync()` does (measured, v29-frame-timeout 2026-12-20: `make -C test proto` checks the
  boundary to the clock, a byte 2^TOW bit times after the last continues the frame and one clock
  later does not, with a small `TOW` in the bench; `make -C test formal` proves it against a
  reference for every reachable state; cocotb `test_cut_frame_timeout` runs the real 888,832
  clocks at the pins). The transmitter, idle for the whole of a command, lends its bit timer as a
  16-bit-time tick, so the timeout costs a 7-bit tick counter: 459 to 466 flip-flops and 21,464 to
  21,718 µm² of cells (measured, `make -C test area`, Yosys 0.33, v28 to v29-frame-timeout-small;
  a 20-bit clock counter, v29-frame-timeout, measured 479 and 22,643); the 1 × 2 GDS above was
  hardened from older source and has to be re-run.
* **A late deadline fires at once, and nothing says it was late.** A write takes six bytes
  (26,040 clocks, about 0.5 ms, at 115,200 baud and 50 MHz), so a host cannot hit an exact tick that close. A deadline
  that has already passed when the write commits fires on the next clock, with the programmed
  pulse width (measured: `make -C test proto`, 1,698 ticks late in the bench). Arm deadlines well
  ahead, or read TIME back to see how much margin there was.
* **The window is 2^31 ticks.** The comparator takes the signed difference, so a deadline up to
  2^31 - 1 ticks ahead waits (about 43 s at 50 MHz), and one further ahead reads as late and fires
  at once. Both sides are checked with 5,000 ticks of margin.

A read reply is one sample: the port loads the whole word in the clock it reads the register, so
the four bytes of a TIME reply belong to one tick even though the timebase moves about 700 ticks
while they are sent, and an edge captured while an EVENT reply is going out waits for the next
read (both checked in `make proto`).

The timing unit's reference model (`make -C test syncref`) found that an edge arriving while a
multi-pin burst was still being queued (up to 7 clocks) replaced the waiting events without a
trace. Fixed 2026-10-26 in the timing unit shared with Tiqora: the waiting events are still
dropped, but the overflow flag now says so, and `make proto` checks it.

What has *not* been done yet: a run on a real Basys 3. The area has been
measured against the real sky130 library; see [Area](#area).

---

## Manufacturing facts

| | |
|---|---|
| Process / PDK | SkyWater SKY130 (130 nm), sky130A from open_pdks `8afc8346`, cells `sky130_fd_sc_hd` |
| Die area | 161.00 × 225.76 µm = 36,347 µm² (1 × 2 Tiny Tapeout tiles) |
| IOs | 24 general-purpose (8 in, 8 out, 8 bidirectional) + `clk` + `rst_n`, all used; whole chip: 64-pin QFN |
| IO cell | `sky130_ef_io__gpiov2_pad`, 80.000 µm wide (its pitch when abutted) × 197.965 µm, from the PDK's LEF |
| Metal layers | li1, met1 to met4 used; met5 is Tiny Tapeout's power grid |
| Power | core 1.8 V (`VPWR`), ground 0 V (`VGND`), pad IO 3.3 V on the demo board (1.71 to 5.5 V allowed) |
| Other IP needed | Tiny Tapeout pad ring, multiplexer and power grid; a host computer on the serial port |

Every row with its source file, command or GitHub run, including how to read the IO cell
pitch yourself: [docs/MANUFACTURING.md](docs/MANUFACTURING.md). What it is good for at 130 nm
and on smaller processes: [docs/APPLICATIONS.md](docs/APPLICATIONS.md). Tape-out and FPGA
references: [docs/LIBRARY.md](docs/LIBRARY.md).

## Area

**Measured**, not estimated. Yosys maps the design onto the real sky130_fd_sc_hd standard cell
library, minus the cells this design's flow excludes (`src/synth_exclude.cells`: the PDK's
`no_synth.cells` without its drive-strength-1 entries): 2,529 cells, 458 of them flip-flops,
**21,322 µm²** (measured, main 168fc84, 2026-10-27, Yosys 0.33, `make -C test area`).

| Tile | At 60% utilisation | At 70% | Verdict |
|---|---:|---:|---|
| 1x1 | 198% | 170% | does not fit |
| **1x2** | **98%** | **84%** | **fits: this is what it submits** |
| 2x2 | 47% | 40% | plenty of room |

That is 59% of the 1 × 2 die before the flow adds buffers, taps and clock tree; after placement
the cells fill 82% of the core (GitHub run 40624495043). With the PDK's default list, which
also bans the drive-strength-1 cells, the same design is 25,033 µm², 69% of the die, and placement
fails with `DPL-0036`. That is why `src/config.json` points LibreLane at `src/synth_exclude.cells`.

A 1x1 was the original goal and it is not reachable with this feature
set. The serial host port alone — receiver, transmitter and protocol
engine — is about 38% of a 1x1 tile, and the timebase, comparators and
event queue take more than the rest. Cutting to one trigger and a 16-bit
rate trim only got it to 160% of a 1x1.

A pre-PDK estimate put this at 21,345 um^2, within 0.1% of the measured
number, but only because the flow's cell list allows the small cells: with
the PDK's default list it is 17% low. No substitute for the real library.

One optimisation was tried and reverted. Rewriting the comparator's
`(now + 1) - deadline >= 0` as `now - deadline >= -1` looks like it saves
a 32-bit adder per channel. Measured, it was 1,000 um^2 **worse**:
synthesis already shares the single `now + 1` incrementer across all
three channels, while the rewrite needs a 32-input AND tree in each one.
The note is in `sync_compare.sv` so nobody tries it again.

**Reproduce it yourself:**

```bash
cd test
make area LIB=~/ttsetup/pdk/sky130A/libs.ref/sky130_fd_sc_hd/lib/sky130_fd_sc_hd__tt_025C_1v80.lib
```

That maps the design onto the real sky130 library and prints utilisation
for every tile size with a fits / tight / does not fit verdict. Set
`tiles` in `info.yaml` to the smallest size it calls "fits".

---

## Running the checks

```bash
cd test
make sim      # the serial host port testbench, the recorded tour, the docs and site checks
make tour     # only the recorded tour (13 checks); then python3 ../docs/tools/traces.py
make lint     # Verilator -Wall
make synth    # Yosys elaboration
make area LIB=<path>   # real sky130 area: cells, flip-flops, fit per tile size
make          # the cocotb tests, from the pins only (9 tests)
make -C ../fpga/basys3 sim   # the whole Basys 3 board design (7 checks)
```

Regenerate the images (from the repository root):

```bash
python3 -m pip install klayout pillow
python3 docs/tools/layout_preview.py ~/pdk/sky130A/libs.ref/sky130_fd_sc_hd    # cell-level layout
python3 docs/tools/zoom_animation.py                                           # the zoom
python3 docs/tools/datasheet_stills.py                                         # the zoom as stills, for the PDF
python3 docs/tools/exploded_cell.py ~/pdk/sky130A/libs.ref/sky130_fd_sc_hd "Every register in Tiqora-Serial is built from this cell."
python3 docs/tools/silicon_views.py                                            # pin map, packaging, connections
python3 docs/tools/motion.py                                                   # every tour as an animation (before build_site.py)
python3 docs/tools/atlas.py && python3 docs/tools/build_site.py                # the explorer site (atlas needs Yosys)
python3 docs/tools/readme_media.py                                             # the README animation
```

Any Yosys version works. `make area` prefers `~/oss-cad-suite/bin/yosys`
if you have it, and finds your sky130 library automatically.

## Design

The explorer site is meant to read like a logic analyser's capture, kept calm enough for long
reading. We call the direction **Scope**; it is shared, file for file, with
[Tiqora's explorer](https://github.com/Normansrule/tiqora-skywater130#design).

- **Time runs left to right.** A thin cycle ruler under the header marks each section as a tick
  and follows your place on the page. Recorded traces are amber; the cursor that marks "now",
  links and focus rings are one cool probe blue. Light mode is the capture printed on paper;
  dark mode is the instrument's screen.
- **Readable first.** Body text is Atkinson Hyperlegible Next and values are Atkinson
  Hyperlegible Mono, both drawn so that 0/O and 1/l/I never get confused. Headings use Barlow
  Semi Condensed, the lettering of an instrument's front panel. Lines stay around 56
  characters. All three fonts are SIL Open Font License files inlined into the pages.
- **Colour never carries meaning alone.** Every evidence label has a word and a drawn shape,
  every signal row and block has its name, and the block colours were checked for
  colour-vision deficiency in both themes.
- **Motion is physical and quiet.** The tour cursor and the deadline lab move on a critically
  damped spring: they arrive quickly and settle without bouncing. Buttons give a 0.97 press.
  With reduced motion turned on, everything jumps straight to its end state.
- **The overview opens like a product page.** The name, then the tile of real cells lying tilted
  in perspective; as you scroll the copy lifts away and the tile settles flat, straight into the
  zoom. Then four big numbers, each with how it was obtained. Scroll sets the target and the
  same spring follows it; with reduced motion the tile simply rests flat.
- **The Basys 3 board is a recording too, and it plays live.** On the overview you can play or
  drag through the recorded run (`docs/site/lib/board.js`); the README shows the same run as an
  animation. It looks like the board (green board, red 7-segment digits, green LEDs at their real
  duty cycle) but every frame comes from a simulation, and its corner says *Simulated board, not
  a real one*.
- **The zoom is drawn the way [Visual 6502](http://www.visual6502.org/) draws a die**: every
  layer as translucent colour on black. The cells and their geometry are this design's real
  sky130 cells (`docs/tools/die_map.py`); their positions come from a row packer, not a placer,
  and the page says so at every zoom level. No Visual 6502 code or data is used, only the idea
  of the view. With reduced motion it becomes four still views with buttons.
- **Honest about where numbers come from.** Labs say *computed* and link to the recording they
  are derived from; the zoom says *illustrative* where it is; nothing is drawn by hand.

Every page works without JavaScript as plain text, keeps its keyboard controls, and has no
horizontal scroll at phone width.

## Repository

```
src/sync/      the timing unit: timebase, capture, event queue, deadline comparators
               (byte-identical to Tiqora's, docs/shared_timing.sha256)
src/uart/      serial receiver, transmitter and the host port that decodes commands
src/tp_sync_soc.sv  the design;  tt_um_normansrule_tiqora_serial.sv  pin wrapper
src/config.json  hardening configuration
sw/            tpctl.py (host library and command line), examples/
test/          testbenches, the recorded tour, cocotb tests
fpga/basys3/   the Digilent Basys 3 build; rec_basys3.sv records a simulated run (make record)
docs/site/     the explorer site: pages/ (templates), lib/ (shared styles, scripts and fonts),
               data/ (atlas, tours, die map), and the built pages next to them
docs/fpga/     the recorded Basys 3 run behind the board animation
docs/tools/    atlas.py, traces.py, die_map.py, build_site.py, check_site.py, readme_media.py,
               motion.py, site_shots.py, fpga_media.py, tt_floorplan.py: the site and its README pictures; the other images' generators
syn/           synthesis and area scripts
```

## Maintainer

Maintained by [@Normansrule](https://github.com/Normansrule); see [MAINTAINERS.md](MAINTAINERS.md).

## Licence

Apache-2.0. The sky130 PDK is by SkyWater and Google; fabrication would be through Tiny Tapeout.
