# Makefile — test and check Tiqora-Serial.
#
#   make            cocotb + Icarus, the Tiny Tapeout standard flow
#   make sim        the self-checking Icarus testbenches (no cocotb needed)
#   make fuzz       random host traffic against test/fuzz.py's protocol model
#                   (FUZZ_SEEDS="1 2 3", FUZZ_FRAMES=n)
#   make lint       Verilator -Wall
#   make warnings   lint, plus Yosys synthesis with zero warnings
#   make synth      Yosys elaboration and flip-flop count
#   make area LIB=/path/to/sky130_fd_sc_hd__tt_025C_1v80.lib
#                   REAL sky130 cell area against every tile size

SIM ?= icarus
TOPLEVEL_LANG ?= verilog
SRC = ../src

RTL  = $(SRC)/tp_pkg.sv
RTL += $(SRC)/sync/sync_timebase.sv
RTL += $(SRC)/sync/sync_capture.sv
RTL += $(SRC)/sync/sync_event_fifo.sv
RTL += $(SRC)/sync/sync_compare.sv
RTL += $(SRC)/sync/sync_unit.sv
RTL += $(SRC)/tp_drive.sv
RTL += $(SRC)/uart/tp_uart_rx.sv
RTL += $(SRC)/uart/tp_uart_tx.sv
RTL += $(SRC)/uart/tp_host_uart.sv
RTL += $(SRC)/tp_sync_soc.sv
RTL += $(SRC)/tt_um_normansrule_tiqora_serial.sv

# cocotb: RTL by default; `make GATES=yes` runs the same tests on the
# gate-level netlist that Tiny Tapeout's CI copies in after hardening.
ifneq ($(GATES),yes)
SIM_BUILD        = sim_build/rtl
VERILOG_SOURCES  = $(RTL) tb.v
else
SIM_BUILD        = sim_build/gl
COMPILE_ARGS    += -DGL_TEST -DFUNCTIONAL -DUSE_POWER_PINS -DSIM -DUNIT_DELAY=\#1
VERILOG_SOURCES  = $(PDK_ROOT)/sky130A/libs.ref/sky130_fd_sc_hd/verilog/primitives.v
VERILOG_SOURCES += $(PDK_ROOT)/sky130A/libs.ref/sky130_fd_sc_hd/verilog/sky130_fd_sc_hd.v
VERILOG_SOURCES += $(PWD)/gate_level_netlist.v tb.v
endif
COMPILE_ARGS += -g2012
TOPLEVEL = tb
COCOTB_TEST_MODULES = test

.PHONY: coverage formal formal-mutants equiv warnings sim lint synth area uart tour clean-sim explorer proto fuzz shared syncref syncdiff audit-mutants tpctl wave qualify targets targets-bench targets-gl blueprint review basys3
.PHONY: views views-lockstep views-page views-mutants

sim: uart proto fuzz tpctl tour shared syncref syncdiff docs
	@echo ""
	@echo "all testbenches finished — check for FAILED above"

# Tape-out targets (targets/*.toml, syn/targets/tapeout.py): the generated
# Caravel and Openframe tops and the plain macro run in lockstep with the
# Tiny Tapeout top on the same host commands; then the framework checks its
# rules, lints the target tops and kills its mutants.
TARGET_RTL = $(RTL) $(SRC)/targets/tiqora_serial_macro.sv $(SRC)/targets/tiqora_serial_caravel_core.sv \
             $(SRC)/targets/user_project_wrapper.sv $(SRC)/targets/tiqora_serial_openframe_core.sv \
             $(SRC)/targets/openframe_project_wrapper.sv
SEED ?= 1

targets:
	python3 ../syn/targets/tapeout.py check
	@# -Wno-UNUSEDPARAM as in `make lint`: tp_pkg.sv's shared constants
	verilator --lint-only -Wall -Wno-UNUSEDPARAM --timing $(RTL) $(SRC)/targets/tiqora_serial_macro.sv --top-module tiqora_serial_macro
	verilator --lint-only -Wall -Wno-UNUSEDPARAM --timing $(TARGET_RTL) --top-module user_project_wrapper
	verilator --lint-only -Wall -Wno-UNUSEDPARAM --timing $(TARGET_RTL) --top-module openframe_project_wrapper
	verilator --lint-only -Wall -Wno-UNUSEDPARAM --timing -DUSE_POWER_PINS $(TARGET_RTL) --top-module user_project_wrapper
	verilator --lint-only -Wall -Wno-UNUSEDPARAM --timing -DUSE_POWER_PINS $(TARGET_RTL) --top-module openframe_project_wrapper
	$(MAKE) --no-print-directory targets-bench
	python3 ../syn/targets/tapeout.py mutants
	python3 ../syn/targets/tapeout.py rtl-mutants

targets-bench:
	iverilog -g2012 -o tb_targets.vvp -s tb_targets $(TARGET_RTL) tb_targets.sv
	sh vv.sh tb_targets.vvp +SEED=$(SEED)

# Gate-level lockstep (python3 syn/targets/tapeout.py glsim TARGET): the same
# bench with one target's netlist, on its PDK's cell models, in place of
# that target's RTL (GL_EXCLUDE). tapeout.py fills in the variables.
GL_NL ?=
GL_MODELS ?=
GL_DEFS ?=
GL_EXCLUDE ?=
targets-gl:
	@test -n "$(GL_NL)" || { echo "targets-gl: run it through tapeout.py glsim"; exit 2; }
	iverilog -g2012 $(GL_DEFS) -o tb_targets_gl.vvp -s tb_targets $(filter-out $(GL_EXCLUDE),$(TARGET_RTL)) $(GL_NL) $(GL_MODELS) tb_targets.sv
	sh vv.sh tb_targets_gl.vvp +SEED=$(SEED)

uart:
	iverilog -g2012 -o tb_uart.vvp -s tb_uart $(RTL) sync_tap.sv tb_uart.sv
	sh vv.sh tb_uart.vvp

proto:
	iverilog -g2012 -o tb_proto.vvp -s tb_proto $(RTL) sync_tap.sv tb_proto.sv
	sh vv.sh tb_proto.vvp

# Random host traffic: test/fuzz.py writes a random byte stream (writes, reads,
# pings, cut frames, random command bytes, bytes sent mid-reply) and what its
# own protocol model expects; tb_fuzz.sv plays it at the pins and logs every
# reply byte and register access; fuzz.py compares.
FUZZ_SEEDS  ?= 1 2 3 4
FUZZ_FRAMES ?= 300
fuzz:
	@iverilog -g2012 -o tb_fuzz.vvp -s tb_fuzz $(RTL) tb_fuzz.sv
	@n=0; for s in $(FUZZ_SEEDS); do \
	  python3 fuzz.py gen $$s $(FUZZ_FRAMES) fuzz_in_$$s.txt fuzz_expect_$$s.txt || exit 1; \
	  sh vv.sh tb_fuzz.vvp +IN=fuzz_in_$$s.txt +OUT=fuzz_out_$$s.txt > fuzz_$$s.log 2>&1 \
	    || { cat fuzz_$$s.log; echo "*** fuzz: seed $$s did not finish"; exit 1; }; \
	  python3 fuzz.py check fuzz_expect_$$s.txt fuzz_out_$$s.txt || { echo "*** fuzz: seed $$s failed"; exit 1; }; \
	  n=$$((n+1)); \
	done; echo "fuzz: $$n seeds passed ($(FUZZ_SEEDS))"

# The explorer's guided tours, recorded from this RTL at the submitted top's pins
# at 115,200 baud: every narrated step checked, the trace written to
# tour_trace.txt for docs/tools/traces.py.
tour:
	@iverilog -g2012 -o tb_tour.vvp -s tb_tour $(RTL) tb_tour.sv > tb_tour.log 2>&1 || { cat tb_tour.log; exit 1; }
	vvp -n tb_tour.vvp +TRACE=tour_trace.txt +PROBE=schematic_probe.txt > tour_out.txt; s=$$?; cat tour_out.txt; [ $$s -eq 0 ] && grep -q "TOUR TRACE PASSED" tour_out.txt

# Verilator -Wall with no command-line waivers. tp_pkg carries the full
# chip's RV32I and Xpulse constants, which this build never uses; the
# UNUSEDPARAM waiver for them sits inside the package (src/tp_pkg.sv),
# so the Tiny Tapeout flow's own linter is silent too.
lint:
	verilator --lint-only -Wall --timing $(RTL) --top-module tt_um_normansrule_tiqora_serial

# Zero tool warnings: Verilator -Wall and Yosys synthesis must both be silent.
warnings: lint
	cd .. && yosys -s syn/synth_check.ys > /tmp/tp_yosys_warn.log 2>&1 || { tail -20 /tmp/tp_yosys_warn.log; exit 1; }
	@if grep -i "warning" /tmp/tp_yosys_warn.log; then echo "FAIL  Yosys printed warnings"; exit 1; fi
	@echo "Verilator and Yosys: 0 warnings"

synth:
	cd .. && yosys -s syn/synth_check.ys
	@grep -E "DFF|cells" ../syn/stat.txt | head -20

area:
	cd .. && bash syn/area_sky130.sh $(LIB)

clean-sim:
	rm -f *.vvp *.vcd

COCOTB_MAKEFILES := $(shell cocotb-config --makefiles 2>/dev/null)
ifneq ($(COCOTB_MAKEFILES),)
include $(COCOTB_MAKEFILES)/Makefile.sim
endif

# every link, image, make target and script the docs mention must exist
docs:
	cd .. && python3 docs/tools/check_docs.py
	cd .. && python3 docs/tools/progress.py --check
	cd .. && python3 docs/tools/check_site.py
	cd .. && python3 docs/tools/die_map.py --check
	cd .. && python3 docs/tools/motion.py --check
	cd .. && python3 docs/tools/routed_map.py --check
	cd .. && python3 docs/tools/routed_map.py --mutants
	cd .. && python3 docs/tools/blueprint.py --check
	cd .. && python3 docs/tools/blueprint.py --mutants
	cd .. && python3 docs/tools/tt_floorplan.py --check
	cd .. && python3 docs/tools/tt_floorplan.py --mutants
	cd .. && python3 docs/tools/review.py --check
	cd .. && python3 docs/tools/review.py --mutants
	cd .. && python3 docs/tools/vplan.py --check
	cd .. && python3 docs/tools/vplan.py --mutants
	cd .. && python3 docs/tools/train_wave.py --check
	cd .. && python3 docs/tools/train_wave.py --mutants
	cd .. && python3 docs/tools/meter_wave.py --check
	cd .. && python3 docs/tools/meter_wave.py --mutants
	cd .. && python3 docs/tools/loop_wave.py --check
	cd .. && python3 docs/tools/loop_wave.py --mutants
	cd .. && python3 docs/tools/spectrum.py --check
	cd .. && python3 docs/tools/hero.py --check
	cd .. && python3 docs/tools/hero.py --mutants
	cd .. && python3 docs/tools/datasheet.py --check
	cd .. && python3 docs/tools/datasheet.py --mutants
	cd .. && python3 docs/tools/schematic.py --check
	cd .. && python3 docs/tools/schematic.py --mutants
	cd .. && python3 docs/tools/cards.py --check
	cd .. && python3 docs/tools/cards.py --mutants
	cd .. && python3 docs/tools/site_lint.py
	cd .. && python3 docs/tools/site_lint.py --mutants

# The blueprint sheet (docs/images/blueprint.svg, docs/site/blueprint.html):
# drawn from the atlas, checked against it, mutants, and the page in a real
# browser (needs node and playwright; a missing one fails, it is not skipped).
blueprint:
	cd .. && python3 docs/tools/blueprint.py --check
	cd .. && python3 docs/tools/blueprint.py --mutants
	cd .. && node docs/tools/blueprint_page_test.js "$$PWD/docs/site/blueprint.html"

# The design-review deck (docs/site/review.html, from docs/review.json): its
# claims checked against their sources, mutants, and the deck in a real browser
# (needs node and playwright; a missing one fails, it is not skipped).
review:
	cd .. && python3 docs/tools/review.py --check
	cd .. && python3 docs/tools/review.py --mutants
	cd .. && node docs/tools/review_page_test.js "$$PWD/docs/site/review.html"

# the explorer site: atlas against the RTL (needs Yosys), tours against a fresh
# simulation, then the site itself
explorer:
	@if command -v yosys > /dev/null; then cd .. && python3 docs/tools/atlas.py --check; else echo "explorer: yosys not found, atlas check skipped"; fi
	cd .. && python3 docs/tools/traces.py --check
	cd .. && python3 docs/tools/schematic.py --check-sim
	cd .. && python3 docs/tools/check_site.py

# Formal proofs (Yosys SAT, k-induction) that the timing unit's speed rewrites change
# nothing: the timebase's carry look-ahead and the comparator's stored deadline - 1
# against the plain versions they replaced, every input sequence from reset.
# Needs a native Yosys, so it is not part of `sim` (CI's test job has none).
equiv:
	cd .. && yosys -q -s syn/timebase_equiv.ys > /dev/null && echo "timebase look-ahead: proven equivalent"
	cd .. && yosys -q -s syn/compare_equiv.ys > /dev/null && echo "comparator deadline - 1: proven equivalent"
	cd .. && yosys -q -s syn/unit_select_equiv.ys > /dev/null && echo "late operand select: proven equivalent"

# Formal proofs of the shared timing unit (syn/formal/, identical to Tiqora's):
# the timebase counts exactly, an armed deadline fires on its tick, pulses last pw,
# the event queue keeps every event in order or flags overflow, and a pin edge is
# captured a constant 3 clocks later (the glitch filter is proven too). Then the
# host port: its UART sends and receives 8N1 frames exactly (a bad stop bit is
# dropped), and the command protocol makes one register access per complete
# command and answers with exactly the documented reply. Last, the wave meter
# (sw/wave_proof.py): the real tpctl.wave_from_events, run symbolically, matches
# its reference for every 27-bit timestamp. Needs yosys, z3 and Python z3
# (apt python3-z3; pip's z3-solver also installs a z3 command that shadows the
# system one, and yosys-smtbmc was far slower with it).
formal:
	cd .. && sh syn/formal/run.sh
	cd .. && python3 sw/wave_proof.py

# Break the timing unit and the host port 39 ways and the wave meter 6 ways;
# every break must make `make formal` fail.
formal-mutants:
	cd .. && python3 syn/formal/mutants.py
	cd .. && python3 sw/wave_proof.py --mutants

# The timing unit (src/sync/*.sv) and its reference model are shared, byte for byte, between Tiqora and
# Tiqora-Serial. docs/shared_timing.sha256 is identical in both repositories;
# editing one copy without updating both manifests fails here.
shared:
	cd .. && sha256sum -c --quiet docs/shared_timing.sha256 && echo "shared timing unit: $$(wc -l < docs/shared_timing.sha256) files match the manifest"
	cd .. && sha256sum -c --quiet docs/shared_flow.sha256 && echo "shared tape-out flow: $$(wc -l < docs/shared_flow.sha256) files match the manifest"

# The timing unit against a Python reference model (sync_model.py), every
# output compared on every clock: 60,000 random clocks of pins, Xpulse
# instructions and register accesses, in three configurations (Tiqora,
# Tiqora-Serial, and a small stress build that overflows its queue often).
# The timing unit inside the whole chip, driven by the real UART host port
# in tb_uart and tb_proto, replayed clock for clock through the same
# reference model (sync_tap.sv). Tiqora runs the same model on traces from
# its CPU front end, so both chips are held to one statement of the unit.
syncdiff:
	iverilog -g2012 -o tb_uart_tap.vvp -s tb_uart $(RTL) sync_tap.sv tb_uart.sv
	iverilog -g2012 -o tb_proto_tap.vvp -s tb_proto $(RTL) sync_tap.sv tb_proto.sv
	vvp -n tb_uart_tap.vvp +SYNCTAP=tap_uart.txt > /dev/null
	vvp -n tb_proto_tap.vvp +SYNCTAP=tap_proto.txt > /dev/null
	python3 sync_model.py --taps tap_uart.txt tap_proto.txt

# Line and toggle coverage of the RTL under src/ from the self-checking
# benches, rebuilt with Verilator (test/coverage.py). Each bench must also pass
# there, or print what it prints under Icarus. The floors are the measured
# totals (Verilator 5.020, 2026-11-26): a change that stops a bench reaching
# code fails here. Lines left unrun are listed in coverage_report.txt and
# explained in docs/TESTING.md.
COV_BENCHES = uart proto tpctl tour
coverage:
	python3 coverage.py --min-line 94.8 --min-toggle 67.9 $(COV_BENCHES)

audit-mutants:
	python3 audit_mutants.py

syncref:
	python3 sync_model.py --suite

# The host tool's own checks: frame building, reply parsing and the status
# and event word decoders, against a fake chip (no serial port needed).
tpctl:
	python3 ../sw/tpctl.py selftest
	python3 ../sw/tpctl.py qualify-selftest

# The host wave meter and pulse train (tpctl.py measure_wave, pulse_train) on
# the RTL through the pins, running the real tpctl library: only these three
# cocotb tests (the full cocotb run, `make`, has them too). The filter is
# quoted because the cocotb makefile pastes it into a shell command unquoted.
# the Basys 3 board bench at its pins (fpga/basys3/tb_basys3.sv), from here so
# audit_mutants.py can aim a mutant at it
basys3:
	$(MAKE) -C ../fpga/basys3 --no-print-directory sim

wave:
	@rm -f results.xml
	PULSE_TRACE=$(CURDIR)/train_raw.txt METER_TRACE=$(CURDIR)/meter_raw.txt METER_FAST_TRACE=$(CURDIR)/meter_fast_raw.txt $(MAKE) results.xml "COCOTB_TEST_FILTER='test_(wave|pulse)'"
	@! grep -q "<failure" results.xml && grep -q 'name="test_wave_meter_too_fast"' results.xml \
	  && grep -q 'name="test_pulse_train"' results.xml \
	  && echo "WAVE METER TESTS PASSED" || { echo "WAVE METER TESTS FAILED"; exit 1; }
	python3 ../docs/tools/train_wave.py --extract train_raw.txt train_trace.txt
	cmp train_trace.txt ../docs/images/train_trace.txt || { echo "*** the pulse-train trace moved: cp test/train_trace.txt docs/images/ and run python3 docs/tools/train_wave.py"; exit 1; }
	python3 ../docs/tools/meter_wave.py --extract meter_raw.txt meter_fast_raw.txt meter_trace.txt
	cmp meter_trace.txt ../docs/images/meter_trace.txt || { echo "*** the wave-meter trace moved: cp test/meter_trace.txt docs/images/ and run python3 docs/tools/meter_wave.py"; exit 1; }

# Board qualification (tpctl.py qualify): the checker against a simulated
# board, good and broken, then the unmodified checker on the RTL through the
# pins (cocotb test_board_qualify).
qualify:
	python3 ../sw/tpctl.py qualify-selftest
	@rm -f results.xml
	LOOP_TRACE=$(CURDIR)/loop_raw.txt $(MAKE) results.xml COCOTB_TEST_FILTER=test_board_qualify
	@! grep -q "<failure" results.xml && grep -q 'name="test_board_qualify"' results.xml \
	  && echo "BOARD QUALIFY TESTS PASSED" || { echo "BOARD QUALIFY TESTS FAILED"; exit 1; }
	python3 ../docs/tools/loop_wave.py --extract loop_raw.txt loop_trace.txt
	cmp loop_trace.txt ../docs/images/loop_trace.txt || { echo "*** the loopback trace moved: cp test/loop_trace.txt docs/images/ and run python3 docs/tools/loop_wave.py"; exit 1; }
# ---- "Inside a gate" (docs/site/views.html): every view checked against the next
# layout == transistors (KLayout LVS + an independent geometric check),
# transistors == liberty gate (switch level, every input), gates == RTL
# (lockstep: real host commands on the serial line, six runs), the receiver's
# state diagram == behaviour, every link on the page resolves, the page itself
# in a browser, and mutants that each of those checks must catch.
# Needs: pip klayout, Icarus, node + Playwright (the page test is skipped without them).
# seed[:option]; RESETS adds random mid-run resets (the only way the receiver
# leaves S_DATA for S_IDLE, so the diagram's reset arrows get taken)
# TIMEOUT cuts every 8th command short and leaves a silence near the host
# port's 888,832-clock frame timeout, alternately just inside and just past
# it, so the timeout's gates are compared too (that run needs its own length)
VIEWS_RUNS = 1 2 3 4:RESETS 5:RESETS 6:RESETS 7:TIMEOUT
VIEWS_CYCLES ?= 200000
VIEWS_TIMEOUT_CYCLES ?= 2200000
views: views-lockstep
	cd .. && python3 docs/tools/views_switch.py
	cd .. && python3 docs/tools/views_lvs.py
	cd .. && python3 test/views/mini_lvs.py
	cd .. && python3 docs/tools/views_build.py --check
	cd .. && python3 test/views/check_views.py
	$(MAKE) views-page
	$(MAKE) views-mutants

views-lockstep:
	mkdir -p views_gl
	rm -f views_gl/*
	python3 views/netlist_v.py views_gl G_
	iverilog -g2012 -o views_gl/tb_lockstep.vvp -s tb_lockstep $(RTL) views_gl/cells.v views_gl/netlist.v views/tb_lockstep.sv
	@for r in $(VIEWS_RUNS); do \
	  seed=$${r%%:*}; opt=""; [ "$$r" != "$$seed" ] && opt=+$${r#*:}; \
	  cyc=$(VIEWS_CYCLES); [ "$$opt" = "+TIMEOUT" ] && cyc=$(VIEWS_TIMEOUT_CYCLES); \
	  sh vv.sh views_gl/tb_lockstep.vvp +CYCLES=$$cyc +SEED=$$seed +FSMLOG=views_gl/fsm_$$seed.log $$opt > views_gl/run_$$seed.log 2>&1; st=$$?; \
	  cat views_gl/run_$$seed.log; \
	  [ $$st -eq 0 ] || exit 1; \
	done
	python3 views/fsm_check.py views_gl/fsm_*.log

views-page:
	@if node -e "require('playwright')" 2>/dev/null; then node views/page_test.js; else echo "views-page: Playwright not found, browser test skipped"; fi

views-mutants:
	cd .. && python3 test/views/mutants.py
