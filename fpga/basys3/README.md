# Tiqora-Serial on a Digilent Basys 3

Run the exact 1 × 2 tile RTL on a [Digilent Basys 3](https://digilent.com/reference/programmable-logic/basys-3/start)
(Artix-7 XC7A35T). The board's USB port is the host link, so `sw/tpctl.py` talks to the FPGA
exactly as it will talk to the chip on the Tiny Tapeout demo board.

## What you need

A Basys 3, a micro-USB cable, and [Vivado ML Standard](https://www.xilinx.com/support/download.html)
(free; the XC7A35T is supported). Nothing else.

## The board, as Tiqora-Serial sees it

| Board | Pin | Function |
|---|---|---|
| 100 MHz oscillator | `clk` | divided to 50 MHz, so the serial port runs at 115,200 baud (clk / 434) |
| BTNC | reset | |
| USB serial | `ui_in[3]` RX, `uo_out[4]` TX | the host link |
| SW0–SW2 | `ui_in[0..2]` | CAP0–CAP2 |
| BTNL / BTNR / BTNU (or SW4–6) | `ui_in[4..6]` | CAP3–CAP5 |
| SW7 | `ui_in[7]` | CAP6 |
| BTND (or SW8) | `uio_in[0]` | CAP7 |
| LED 0–7 | `uo_out` | TRIG0–2, EVT, TX, OVF, HB (heartbeat), EVTP |
| LED 8 | | reset released |
| LED 9–15 | `uio_out[1..7]` | ACT and the live event-queue bits |
| 7-segment | `uo_out` · `ui_in` in hex | |

## Build, load, talk to it

```bash
cd fpga/basys3
make bit && make prog                               # Vivado: build and load (~5 min)
python3 ../../sw/tpctl.py --port /dev/ttyUSB1 ping  # second serial port of the board; COMx on Windows
python3 ../../sw/tpctl.py --port /dev/ttyUSB1 time
python3 ../../sw/tpctl.py --port /dev/ttyUSB1 --help
```

Enable a capture channel, press BTNL, and read back its timestamp to the 20 ns tick; fire a
trigger with `pulse` and watch LED 0. LED 6 (heartbeat) blinks with no host attached at all.

## Qualify your board, in one command

The first real-board run should be the qualification. No Vivado needed:

```bash
make bit-open            # or take the prebuilt build/open/tiqora_serial_basys3.bit
openFPGALoader -b basys3 build/open/tiqora_serial_basys3.bit          # or Vivado's hardware manager
pip install pyserial
python3 ../../sw/tpctl.py -p /dev/ttyUSB1 qualify --bit build/open/tiqora_serial_basys3.bit   # COM5 etc. on Windows
```

`tpctl.py qualify` checks four things through the serial port alone, prints PASS or FAIL for each,
writes `qualify_report.md` (date, port, the bitstream's SHA-256, each verdict) and exits 0 only if
all pass:

1. **link**: ping answers with protocol version 1
2. **clock**: two TIME reads 5 s apart, timed by your computer: the timebase runs at 50 MHz within
   1% (a wrong clock divider or a wrong bitstream fails here)
3. **step**: an ADJ step of +1,000,000 ticks shows up in the timebase, and -1,000,000 puts it back
4. **train**: three TRIG0 pulses (LED 0) at twice the link's minimum period, each armed in time,
   nothing left armed, the queue never overflowed
5. **loop**, only with `--loopback` and a jumper from TRIG0 (`uo_out[0]`) to CAP0 (`ui_in[0]`)
   on the Tiny Tapeout demo board's headers: the chip stamps both edges of four of its own
   pulses, and the wave meter must read back the period and the 1,000-tick width the deadlines
   asked for, within one tick. This Basys 3 build drives TRIG0 only to LED 0 and CAP0 only from
   switch 0, so the step is for the chip, not this board

Before a board: `make -C ../../test qualify` runs the checker against a simulated board, good and
broken in eight ways (12 cases, three of them the loop step), then the unmodified checker against
the RTL through the pins (cocotb `test_board_qualify`, and `test_board_qualify_loopback` with a
jumper wired in the bench). `make -C ../../test audit-mutants` breaks it 8 ways and must notice.
Send `qualify_report.md` back: it is the evidence that turns "nothing has run on a real board"
into a measured result.

## Simulation, before you have a board

```bash
make sim          # about two minutes
```

The testbench drives the simulated board the way a PC drives the real one, at 115,200 baud:
ping (`5A 01`), two TIME reads that advance, a CFG write, a BTNL press read back as a
channel-3 rising event timestamped after those reads, and a PULSE seen on LED 0. **7 of 7 pass.**
`make resources` estimates about 520 LUTs (2.5%) and 420 flip-flops (1%) of the XC7A35T.

`make netlist` runs the same bench, unchanged, on the netlist the bitstream is placed from (the
`bit-open` Yosys script written out as Verilog, simulated with Yosys's Xilinx cell models): 7 of 7
pass (v24). The bench touches only the board pins, so it can run on both. A broken host port (the
register address taken from the wrong nibble) fails it at 2 checks.

`make record` runs the same session with `rec_basys3.sv` beside the bench, which writes what the
board shows to `docs/fpga/basys3_demo.rec`; `python3 docs/tools/fpga_media.py` turns that into
the README's board animation. It is a simulation: nothing has run on a real board.

## Status

Verified here: Verilator lint, the board-level simulation, Yosys synthesis for Artix-7, the
Tcl scripts' flow (with stand-ins for Vivado's commands), and `make bit-open` (Yosys,
nextpnr-xilinx, prjxray), which builds a bitstream and fails unless nextpnr checked the 50 MHz
clock at 50 MHz; nextpnr ignores the XDC's `create_generated_clock`, so the open flow adds
`create_clock -period 20` on the `clk50` net. Not yet run: Vivado itself and a real board. The
first real test is the qualification above: load the bitstream, run `tpctl.py qualify`, and send
back `qualify_report.md`.
