"""mutants.py — break the shared timing unit (and Tiqora's register file, UART, QSPI bus, wait state machine, accelerators and output-pin reset, and Tiqora-Serial's host port) on purpose and check that
syn/formal/run.sh fails on every one (the proofs are not vacuous).
Usage, from the repository root: python3 syn/formal/mutants.py
(MUTANT_K=<text> runs only the mutants whose name contains it)."""
import subprocess, shutil, os, sys, tempfile
repo = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else '.')
muts = [
 ("fire one tick early", "sync_compare.sv", "assign arm_time_m1 = arm_time - 32'd1;", "assign arm_time_m1 = arm_time - 32'd2;"),
 ("fire one tick late", "sync_compare.sv", "assign arm_time_m1 = arm_time - 32'd1;", "assign arm_time_m1 = arm_time - 32'd0;"),
 ("unsigned compare (wrap bug)", "sync_compare.sv", "assign reached = ($signed(now - deadline_m1[i]) >= 0);", "assign reached = (now >= deadline_m1[i]);"),
 ("never disarms", "sync_compare.sv", "`else\n                    armed[i]       <= 1'b0;\n`endif", "`else\n                    armed[i]       <= 1'b1;\n`endif"),
 ("pulse one tick short", "sync_compare.sv", "if (fire)                        pulse_cnt[i] <= pw;", "if (fire)                        pulse_cnt[i] <= pw - 1'b1;"),
 ("fires while disarmed", "sync_compare.sv", "assign fire = (armed[i] && reached) ||", "assign fire = (reached) ||"),
 ("TADJ swallows the tick", "sync_timebase.sv", "{1'b0, adj_q[15:0]} + 17'd1;", "{1'b0, adj_q[15:0]};"),
 ("TADJ lands in the clock of the write (T3)", "sync_timebase.sv", "now <= adj_pend ? now_adj : now_step;", "now <= adj_we ? now_adj : now_step;"),
 ("free run counts by 2", "sync_timebase.sv", "else          step = frac_co ? 32'd2 : 32'd1;", "else          step = frac_co ? 32'd2 : 32'd2;"),
 ("queue drops `lost` silently", "sync_event_fifo.sv", "if ((push && full) || lost) overflow <= 1'b1;", "if (push && full) overflow <= 1'b1;"),
 ("push into a full queue overwrites", "sync_event_fifo.sv", "assign do_push = push && !full;", "assign do_push = push;"),
 ("queue shows the newest, not the oldest", "sync_event_fifo.sv", "assign rdata = mem[rptr];", "assign rdata = mem[wptr];"),
 ("capture skips a synchroniser flop", "sync_capture.sv", "assign stable[c] = sync1[c];", "assign stable[c] = sync0[c];"),
 ("falling edge reported as rising", "sync_capture.sv", "assign evt_rise = rise;", "assign evt_rise = rise | falling;"),
 ("capture ignores the channel enable", "sync_capture.sv", "assign evt      = en & (", "assign evt      = ("),
 ("both-edges mode misses falling edges", "sync_capture.sv", "(both ? (rise | falling)", "(both ? (rise)"),
 ("glitch filter one sample short", "sync_capture.sv", "else if (&shift)            stable[c] <= 1'b1;", "else if (&shift[FILTW-1:0]) stable[c] <= 1'b1;"),
 ("register write ignores the address", "../core/tp_nregfile.sv", "(we && wa == i[3:0]) ? wd : r[i][3:0]", "(we) ? wd : r[i][3:0]"),
 ("register write lands one nibble off", "../core/tp_nregfile.sv", "r[i] <= {(we && wa == i[3:0]) ? wd : r[i][3:0], r[i][31:4]};", "r[i] <= {r[i][3:0], (we && wa == i[3:0]) ? wd : r[i][31:28], r[i][27:4]};"),
 ("x0 reads non-zero", "../core/tp_nregfile.sv", "qa = 4'd0;", "qa = r[1][3:0];"),
 # reset_pins (syn/formal/reset_pins.txt): one clock of reset from any state
 ("UART stop bit sent as 0", "../periph/tp_uart.sv", "tsh   <= {1'b1, tx_data, 1'b0};", "tsh   <= {1'b0, tx_data, 1'b0};"),
 ("UART transmit bit one clock short", "../periph/tp_uart.sv", "tbits <= tbits - 4'd1;\n            tcnt  <= div;", "tbits <= tbits - 4'd1;\n            tcnt  <= div - 12'd1;"),
 ("UART receiver samples at the bit edge, not mid-bit", "../periph/tp_uart.sv", "rcnt  <= {1'b0, div[11:1]};", "rcnt  <= 12'd1;"),
 ("UART receiver takes the MSB first", "../periph/tp_uart.sv", "rsh <= {rx, rsh[7:1]};", "rsh <= {rsh[6:0], rx};"),
 ("UART overrun ignores the acknowledge", "../periph/tp_uart.sv", "rx_overrun <= rx_valid && !rx_ack;", "rx_overrun <= rx_valid;"),
 ("QSPI store to flash drives the lines", "../bus/qspi_ctrl.sv", "((state == Q_DATA) && cur_we && cur_dev))", "((state == Q_DATA) && cur_we))"),
 ("QSPI streams a fetch from the wrong address", "../bus/qspi_ctrl.sv", "!dev && !we && (addr == next_seq_addr);", "!dev && !we;"),
 ("QSPI stream position advances by two words", "../bus/qspi_ctrl.sv", "                                next_seq_addr <= {addr[23:2], 2'b00} + 24'd4;", "                                next_seq_addr <= {addr[23:2], 2'b00} + 24'd8;"),
 ("QSPI flash dummy one clock short", "../bus/qspi_ctrl.sv", "(DUMMY_FLASH[3:0] + {1'b0, rd_latency})", "(DUMMY_FLASH[3:0] - 4'd1 + {1'b0, rd_latency})"),
 ("QSPI half-word write swaps its bytes", "../bus/qspi_ctrl.sv", "2'd2:    wr_payload = {wdata[23:16], wdata[31:24], 16'd0};", "2'd2:    wr_payload = {wdata[31:24], wdata[23:16], 16'd0};"),
 ("QSPI deselect gap ignores CS_HIGH", "../bus/qspi_ctrl.sv", "desel_cnt   <= CS_HIGH[2:0];\n                            state       <= Q_DESEL;", "desel_cnt   <= 3'd0;\n                            state       <= Q_DESEL;"),
 ("TWAIT leaves one tick early", "../core/tp_ncore.sv", "assign deadline_reached = !t_delta[31];", "assign deadline_reached = !t_delta[31] || (&t_delta);"),
 ("TWAIT compares unsigned (wrap bug)", "../core/tp_ncore.sv", "assign deadline_reached = !t_delta[31];", "assign deadline_reached = (t_now >= mar);"),
 ("TWAIT parks even when the deadline has passed", "../core/tp_ncore.sv", "state <= deadline_reached ? S_FETCH : S_TWAIT;", "state <= S_TWAIT;"),
 ("TWAIT never leaves", "../core/tp_ncore.sv", "S_TWAIT: if (deadline_reached) state <= S_FETCH;", "S_TWAIT: if (1'b0) state <= S_FETCH;"),
 ("modes: GPU instruction legal in any mode", "../core/tp_ncore.sv", "if (is_gpu) legal = (mode == tp_pkg::MODE_GPU) && (f7 == 7'h00);", "if (is_gpu) legal = (f7 == 7'h00);"),
 ("modes: TPU instruction legal in GPU mode", "../core/tp_ncore.sv", "if (is_tpu) legal = (mode == tp_pkg::MODE_TPU) && (f7 == 7'h00) &&", "if (is_tpu) legal = (mode != tp_pkg::MODE_CPU) && (f7 == 7'h00) &&"),
 ("modes: MSET accepts mode 3", "../core/tp_ncore.sv", "ir[31:20] <= 12'd2)", "ir[31:20] <= 12'd3)"),
 ("modes: MGET also switches the mode", "../core/tp_ncore.sv", "else if (state == S_XP && is_mx && f3 == tp_pkg::MF3_SET) mode <= ir[21:20];", "else if (state == S_XP && is_mx) mode <= ir[21:20];"),
 ("modes: PADDUS.B wraps instead of saturating", "../accel/tp_simd.sv", "tp_pkg::GF3_ADDS: y[8*i +: 8] = s[8] ? 8'hFF : s[7:0];", "tp_pkg::GF3_ADDS: y[8*i +: 8] = s[7:0];"),
 ("modes: PAVGU.B rounds down", "../accel/tp_simd.sv", "8'((s + 9'd1) >> 1)", "8'(s >> 1)"),
 ("modes: TMAC multiplies unsigned bytes", "../accel/tp_mac.sv", "32'($signed(a[8*i +: 8]) * $signed(b[8*i +: 8]))", "32'(a[8*i +: 8] * b[8*i +: 8])"),
 ("modes: TRELU zeroes positive sums", "../accel/tp_mac.sv", "(op == tp_pkg::UF3_RELU && acc[31])", "(op == tp_pkg::UF3_RELU && !acc[31])"),
 ("modes: TCLR leaves the accumulator", "../accel/tp_mac.sv", "tp_pkg::UF3_CLR: acc <= 32'd0;", "tp_pkg::UF3_CLR: acc <= acc;"),
 ("host: write data assembled most significant byte first", "../uart/tp_host_uart.sv", "payload <= {rx_data, payload[31:8]};", "payload <= {payload[23:0], rx_data};"),
 ("host: reply sent most significant byte first", "../uart/tp_host_uart.sv", "payload <= {8'd0, payload[31:8]};", "payload <= {payload[23:0], 8'd0};"),
 ("host: a register access lasts two clocks (H4)", "../uart/tp_host_uart.sv", "    assign reg_req   = (state == H_DO);", "    logic f_do_q; always @(posedge clk) f_do_q <= (state == H_DO);\n    assign reg_req   = (state == H_DO) || f_do_q;"),
 ("host: ping answers NAK", "../uart/tp_host_uart.sv", "payload <= {16'd0, VERSION, RSP_MAGIC};", "payload <= {16'd0, VERSION, RSP_NAK};"),
 ("host: write accesses one byte early", "../uart/tp_host_uart.sv", "if (count == 3'd1) state <= H_DO;", "if (count == 3'd2) state <= H_DO;"),
 ("host: unknown command gets no NAK", "../uart/tp_host_uart.sv", "payload <= {24'd0, RSP_NAK};\n                                count   <= 3'd1;\n                                state   <= H_SEND;", "payload <= {24'd0, RSP_NAK};\n                                count   <= 3'd1;\n                                state   <= H_CMD;"),
 ("host: frame timeout never fires", "../uart/tp_host_uart.sv", "assign timeout = (&idle) && to_tick;", "assign timeout = 1'b0;"),
 ("host: frame timeout fires one tick early", "../uart/tp_host_uart.sv", "assign timeout = (&idle) && to_tick;", "assign timeout = (&idle[TOW-5:1]) && to_tick;"),
 ("host: frame timeout fires on reaching all ones, not on the next tick", "../uart/tp_host_uart.sv", "assign timeout = (&idle) && to_tick;", "assign timeout = &idle;"),
 ("host: frame timeout counts clocks, not ticks", "../uart/tp_host_uart.sv", "else                 idle <= idle + (TOW-4)'(to_tick);", "else                 idle <= idle + 1'b1;"),
 ("host: a byte does not restart the frame timeout", "../uart/tp_host_uart.sv", "if (rst || rx_valid) idle <= '0;", "if (rst) idle <= '0;"),
 ("host: a timed-out write is committed", "../uart/tp_host_uart.sv", "state   <= H_CMD;           // cut frame: nothing is written", "state   <= H_DO;            // cut frame: nothing is written"),
 ("host: no timeout while waiting for the address", "../uart/tp_host_uart.sv", "state    <= H_CMD;          // cut frame: drop it", "state    <= H_ADDR;         // cut frame: drop it"),
 ("host UART: receiver samples at the bit edge", "../uart/tp_uart_rx.sv", "if (cnt == (DIVW'(DIV/2) - 1'b1)) begin", "if (cnt == '0) begin"),
 ("host UART: receiver keeps a bad stop bit", "../uart/tp_uart_rx.sv", "if (sync1) valid <= 1'b1;", "valid <= 1'b1;"),
 ("host UART: receiver takes the MSB first", "../uart/tp_uart_rx.sv", "shift <= {sync1, shift[7:1]};", "shift <= {shift[6:0], sync1};"),
 ("host UART: receiver skips a synchroniser flop", "../uart/tp_uart_rx.sv", "sync1 <= sync0;", "sync1 <= rx_pin;"),
 ("host UART: stop bit sent as 0", "../uart/tp_uart_tx.sv", "shift   <= {1'b1, data, 1'b0};", "shift   <= {1'b0, data, 1'b0};"),
 ("host UART: transmit bit one clock long", "../uart/tp_uart_tx.sv", "assign wrap = (cnt == (DIVW'(DIV) - 1'b1));", "assign wrap = (cnt == DIVW'(DIV));"),
 ("host UART: idle timer ticks one bit time early", "../uart/tp_uart_tx.sv", "assign tick = wrap && (&bit_idx);", "assign tick = wrap && (&bit_idx[3:1]);"),
 ("host UART: idle timer ticks every bit time", "../uart/tp_uart_tx.sv", "assign tick = wrap && (&bit_idx);", "assign tick = wrap;"),
 ("host UART: a byte does not restart the idle timer's bit time", "../uart/tp_uart_tx.sv", "cnt    <= (sync || wrap) ? '0 : cnt + 1'b1;", "cnt    <= (wrap) ? '0 : cnt + 1'b1;"),
 ("host UART: a byte does not restart the idle timer's bit count", "../uart/tp_uart_tx.sv", "if (sync)      bit_idx <= 4'd0;", "if (1'b0)      bit_idx <= 4'd0;"),
 ("host UART: the idle timer holds instead of running", "../uart/tp_uart_tx.sv", "cnt    <= (sync || wrap) ? '0 : cnt + 1'b1;", "cnt    <= (sync || wrap) ? '0 : cnt;"),
 ("reset pins: the UART keeps sending a half-sent byte", "../periph/tp_uart.sv", "tbits <= 4'd0;\n            tsh   <= 10'h3FF;", "tbits <= tbits;\n            tsh   <= tsh;"),
 ("reset pins: flash chip select stays where it was", "../bus/qspi_ctrl.sv", "cs_flash_n    <= 1'b1;", "cs_flash_n    <= cs_flash_n;"),
 ("reset pins: output pins keep the program's function select", "../periph/tp_periph.sv", "gpio_sel <= 8'hFF;", "gpio_sel <= gpio_sel;"),
 ("reset pins: bidirectional pins stay driven in reset", "../tt_um_normansrule_tiqora.sv", "assign uio_oe  = rst ? 8'h00", "assign uio_oe  = 1'b0 ? 8'h00"),
]
muts = [m for m in muts if os.path.exists(f"{repo}/src/sync/{m[1]}")]   # Serial has no register file
if not os.path.exists(f"{repo}/syn/formal/reset_pins.txt"):            # nor, yet, a reset-pins proof
    muts = [m for m in muts if not m[0].startswith("reset pins:")]
if os.environ.get("MUTANT_K"):                                          # MUTANT_K=reset: a subset
    muts = [m for m in muts if os.environ["MUTANT_K"] in m[0]]
caught = 0
for name, f, a, b in muts:
    d = tempfile.mkdtemp(prefix="fmut_")
    shutil.copytree(repo + "/src", d + "/src")   # the reset-pins proof reads the whole chip
    p = f"{d}/src/sync/{f}"; s = open(p).read()
    if s.count(a) != 1: print("PATTERN NOT FOUND", name); continue
    open(p, "w").write(s.replace(a, b))
    # only the mutated module's own proofs run (the reset-pins proof for its mutants)
    only = "reset_pins" if name.startswith("reset pins:") else os.path.basename(f)[:-3]
    r = subprocess.run(["sh", "syn/formal/run.sh"], cwd=repo, env={**os.environ, "FORMAL_SRC": d + "/src/sync", "FORMAL_OUT": d + "/out", "FORMAL_ONLY": only}, capture_output=True, text=True)
    fail = [l for l in r.stdout.splitlines() if l.startswith("FAIL")]
    # caught only by a proof failing; a mutant that breaks the build (Yosys) proves nothing
    proof = [l for l in fail if "counterexample" in l or "induction" in l]
    if r.returncode != 0 and proof: caught += 1; print(f"  caught  {name}: {proof[0]}")
    elif r.returncode != 0: print(f"  NOT A PROOF FAILURE  {name}: {fail[0] if fail else r.stdout[-200:]}")
    else: print(f"  MISSED  {name}")
    shutil.rmtree(d)
print(f"formal mutants: {caught} of {len(muts)} caught")
print(f"{len(muts)} checks, {len(muts) - caught} failures")
sys.exit(0 if caught == len(muts) else 1)
