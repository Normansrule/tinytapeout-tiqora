# fpga/basys3/Makefile — Tiqora-Serial on a Digilent Basys 3 (Artix-7 XC7A35T)
#   make sim         simulate the whole board design, driven like a PC drives it (~2 min)
#   make record      the same run, recorded by rec_basys3.sv for docs/tools/fpga_media.py
#   make bit         build the bitstream with Vivado (WebPACK / ML Standard is free for this part)
#   make prog        program the board over USB
#   make resources   Yosys synthesis for Xilinx 7-series: LUT / FF count
#   make bit-open    bitstream without Vivado: Yosys + nextpnr-xilinx + prjxray (build/open)
#   make netlist     the same board bench on the bitstream's synthesized netlist, pins only
SHELL := /bin/bash
.SHELLFLAGS := -o pipefail -ec    # a failing vvp fails make, even behind | grep
SRC = ../../src
RTL = $(SRC)/tp_pkg.sv $(SRC)/sync/sync_timebase.sv $(SRC)/sync/sync_capture.sv \
      $(SRC)/sync/sync_event_fifo.sv $(SRC)/sync/sync_compare.sv $(SRC)/sync/sync_unit.sv \
      $(SRC)/tp_drive.sv $(SRC)/uart/tp_uart_rx.sv $(SRC)/uart/tp_uart_tx.sv $(SRC)/uart/tp_host_uart.sv \
      $(SRC)/tp_sync_soc.sv $(SRC)/tt_um_normansrule_tiqora_serial.sv
.PHONY: sim record bit prog resources clean bit-open netlist
sim:
	@rm -f tb_basys3.vvp    # a stale bench must not pass the test -f below
	@iverilog -g2012 -o tb_basys3.vvp -s tb_basys3 $(RTL) basys3_top.sv tb_basys3.sv 2>&1 | { grep -v 'sorry:' || true; }
	@test -f tb_basys3.vvp
	vvp -n tb_basys3.vvp | grep -v "^VCD"
# the same run, with rec_basys3.sv writing down what the board shows (docs/tools/fpga_media.py)
record:
	@rm -f rec_basys3.vvp
	@iverilog -g2012 -o rec_basys3.vvp -s tb_basys3 -s rec_basys3 $(RTL) basys3_top.sv tb_basys3.sv rec_basys3.sv 2>&1 | { grep -v 'sorry:' || true; }
	@test -f rec_basys3.vvp
	@mkdir -p ../../docs/fpga
	vvp -n rec_basys3.vvp +REC=../../docs/fpga/basys3_demo.rec +RECDIV=434 | grep -v "^VCD"
bit:
	vivado -mode batch -nojournal -nolog -source build.tcl
prog:
	vivado -mode batch -nojournal -nolog -source program.tcl
resources:
	@echo 'read_verilog -sv -DSYNTHESIS $(RTL) basys3_top.sv' > /tmp/tps_xc7.ys
	@echo 'synth_xilinx -family xc7 -top basys3_top -flatten' >> /tmp/tps_xc7.ys
	@echo 'stat' >> /tmp/tps_xc7.ys
	yosys -q -l /tmp/tps_xc7.log -s /tmp/tps_xc7.ys >/dev/null; python3 resources.py /tmp/tps_xc7.log
clean:
	rm -rf *.vvp build

# ---- open-source flow (no Vivado) ----------------------------------------
# Same flow as Tiqora's fpga/basys3 bit-open. CHIPDB: nextpnr-xilinx chip
# database for xc7a35tcpg236-1. PRJXRAY: a checkout with
# build/tools/xc7frames2bit built. FASM_PYTHON: a Python with prjxray's fasm.
YOSYS      ?= yosys
NEXTPNR    ?= nextpnr-xilinx
CHIPDB     ?= xc7a35t.bin
PRJXRAY    ?= prjxray
PRJXRAY_DB ?= $(PRJXRAY)/database/artix7
FASM_PYTHON ?= python3
PART        = xc7a35tcpg236-1
CLK50_NS    = 20.000
CLK50_MHZ   = $(shell python3 -c 'print("%.2f" % (1000/$(CLK50_NS)))')
OPEN_DIR    = build/open
OPEN_BIT    = tiqora_serial_basys3.bit
bit-open:
	mkdir -p $(OPEN_DIR)
	{ echo 'read_verilog -sv -DSYNTHESIS $(abspath $(RTL) basys3_top.sv)'; cat open/map.ys; echo 'tee -o utilization.txt stat'; echo 'write_json basys3.json'; } > $(OPEN_DIR)/bit.ys
	cd $(OPEN_DIR) && $(YOSYS) -q -l synth.log bit.ys > /dev/null
	@# nextpnr-xilinx ignores create_generated_clock (Vivado's clk50 line in
	@# basys3.xdc), so the open flow gets clk50 as a plain 20 ns clock on its net.
	{ cat basys3.xdc; echo 'create_clock -period $(CLK50_NS) -name clk50 [get_nets clk50]'; } > $(OPEN_DIR)/open.xdc
	$(NEXTPNR) --chipdb $(CHIPDB) --xdc $(OPEN_DIR)/open.xdc --json $(OPEN_DIR)/basys3.json --fasm $(OPEN_DIR)/basys3.fasm --seed 1 -l $(OPEN_DIR)/pnr.log
	$(FASM_PYTHON) $(PRJXRAY)/utils/fasm2frames.py --db-root $(PRJXRAY_DB) --part $(PART) --sparse $(OPEN_DIR)/basys3.fasm $(OPEN_DIR)/basys3.frames
	$(PRJXRAY)/build/tools/xc7frames2bit --part_file $(PRJXRAY_DB)/$(PART)/part.yaml --part_name $(PART) \
	    --frm_file $(OPEN_DIR)/basys3.frames --output_file $(OPEN_DIR)/$(OPEN_BIT)
	@grep "Max frequency for clock *'clk50'" $(OPEN_DIR)/pnr.log | tail -1 | tee $(OPEN_DIR)/fmax.txt
	@grep -q "PASS at $(CLK50_MHZ) MHz" $(OPEN_DIR)/fmax.txt || { echo "FAIL  clk50 was not checked at $(CLK50_MHZ) MHz"; exit 1; }
	@sha256sum $(OPEN_DIR)/$(OPEN_BIT) | tee $(OPEN_DIR)/$(OPEN_BIT).sha256
	@echo "$(OPEN_DIR)/$(OPEN_BIT): open-source flow, not Vivado sign-off"

# The board bench (tb_basys3.sv, pins only) on the netlist the bitstream is
# placed from: the same Yosys script as bit-open, written out as Verilog and
# simulated with Yosys's own Xilinx cell models.
YSHARE = $(shell $(YOSYS)-config --datdir)
netlist:
	mkdir -p build/netlist
	{ echo 'read_verilog -sv -DSYNTHESIS $(abspath $(RTL) basys3_top.sv)'; cat open/map.ys; echo 'write_verilog -noattr netlist.v'; } > build/netlist/sim.ys
	cd build/netlist && $(YOSYS) -q -l synth.log sim.ys > /dev/null
	@rm -f build/netlist/gls.vvp
	iverilog -g2012 -o build/netlist/gls.vvp -s tb_basys3 tb_basys3.sv build/netlist/netlist.v \
	    $(YSHARE)/xilinx/cells_sim.v $(YSHARE)/xilinx/cells_xtra.v 2>&1 | { grep -v 'sorry:\|warning' || true; }
	@test -f build/netlist/gls.vvp
	vvp -n build/netlist/gls.vvp | grep -v "^VCD"
