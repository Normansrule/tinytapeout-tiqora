#!/usr/bin/env python3
"""audit_mutants.py — break the RTL on purpose and show the audit checks fail.

Each mutant is one textual edit to one source file. The script copies the
repository to a scratch directory, applies the edit, runs the make target
that should catch it, and counts the mutant as caught only if that target
exits non-zero. The original tree is never touched.

    python3 audit_mutants.py            # run every mutant
    python3 audit_mutants.py -k late    # only mutants whose name contains "late"

A mutant whose edit no longer applies (the source changed) is a failure too,
so the list cannot rot silently.
"""
import os, shutil, subprocess, sys, tempfile

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))

# (name, file, old text, new text, make target in test/)
MUTANTS = [
    ("trace: the committed loopback trace has the jumper a clock slower once",
     "docs/images/loop_trace.txt",
     "t 2147810 cap 1",
     "t 2147811 cap 1",
     "qualify"),
    ("trace: the committed wave-meter trace moves a pin edge by a clock",
     "docs/images/meter_trace.txt",
     "t 160000 cap 0",
     "t 160001 cap 0",
     "wave"),
    ("trace: the committed pulse-train trace shows an edge a clock late",
     "docs/images/train_trace.txt",
     "t 147135 trig 1",
     "t 147136 trig 1",
     "wave"),
    ("late: unsigned deadline compare (no 2^31 window)",
     "src/sync/sync_compare.sv",
     "assign reached = ($signed(now - deadline_m1[i]) >= 0);",
     "assign reached = (now >= deadline_m1[i]);",
     "proto"),
    ("late: fire only on an exact match (a passed deadline never fires)",
     "src/sync/sync_compare.sv",
     "assign reached = ($signed(now - deadline_m1[i]) >= 0);",
     "assign reached = (now == deadline_m1[i]);",
     "proto"),
    ("coherence: bytes 2-4 of a read reply re-sampled one byte later",
     "src/uart/tp_host_uart.sv",
     "payload <= {8'd0, payload[31:8]};",
     "payload <= (count == 3'd4) ? {8'd0, reg_rdata[31:8]} : {8'd0, payload[31:8]};",
     "proto"),
    ("coherence: a read reply touches the register port a second time",
     "src/uart/tp_host_uart.sv",
     "assign reg_req   = (state == H_DO);",
     "assign reg_req   = (state == H_DO) || (state == H_SEND && tx_go && count == 3'd4);",
     "proto"),
    ("syncdiff: trigger pulse one tick short",
     "src/sync/sync_compare.sv",
     "if (fire)                        pulse_cnt[i] <= pw;",
     "if (fire)                        pulse_cnt[i] <= pw - 1'b1;",
     "syncdiff"),
    ("syncdiff: TIME read returns the timebase one tick late",
     "src/sync/sync_unit.sv",
     "tp_pkg::SR_TIME:  reg_rdata = now;",
     "tp_pkg::SR_TIME:  reg_rdata = now + 32'd1;",
     "syncdiff"),
    ("coverage: a slowed timebase ignores its fraction carry",
     "src/sync/sync_timebase.sv",
     "if (rate_neg) step = frac_co ? 32'd0 : 32'd1;",
     "if (rate_neg) step = 32'd1;",
     "uart"),
    ("coverage: the TRATE sign bit is dropped (a slow-down speeds up)",
     "src/sync/sync_timebase.sv",
     "rate_neg <= rate_in[31];",
     "rate_neg <= 1'b0;",
     "uart"),
    # Clearing the backlog outright instead is equivalent here: with a 2-deep
    # queue at most one edge can wait, and it is the one just drained.
    ("coverage: a drained backlog edge is not cleared and goes in again",
     "src/sync/sync_unit.sv",
     "pend_mask <= work_mask & ~sel_mask;",
     "pend_mask <= work_mask;",
     "proto"),
    ("coverage: a backlogged edge takes the next clock's timestamp",
     "src/sync/sync_unit.sv",
     "pend_ts   <= now[26:0];",
     "pend_ts   <= now[26:0] + 27'd1;",
     "proto"),
    # Random host traffic (make fuzz, test/fuzz.py). The first slipped past
    # make proto and make uart until 2026-12-01: their late bytes all land
    # while more than one reply byte is still to go.
    ("fuzz: the port takes commands again while its last reply byte is on the line",
     "src/uart/tp_host_uart.sv",
     "end else if (count == 3'd0 && !tx_busy) begin",
     "end else if (count == 3'd0) begin",
     "fuzz"),
    ("fuzz: the address comes from the high nibble",
     "src/uart/tp_host_uart.sv",
     "reg_addr <= rx_data[3:0];",
     "reg_addr <= rx_data[7:4];",
     "fuzz"),
    ("fuzz: write data bytes go in reversed",
     "src/uart/tp_host_uart.sv",
     "payload <= {rx_data, payload[31:8]};",
     "payload <= {payload[23:0], rx_data};",
     "fuzz"),
    # Frame timeout (tp_host_uart.sv): a cut frame is dropped after 2^TOW
    # silent bit times (DIV << TOW clocks), counted as ticks of the idle
    # transmitter's timer (tp_uart_tx.sv). tb_proto [timeout] checks it to
    # the clock; fuzz.py's model has cut frames left silent past it;
    # tpctl.py resync() waits it out.
    ("timeout: never fires (a cut frame eats the next command)",
     "src/uart/tp_host_uart.sv",
     "assign timeout = (&idle) && to_tick;",
     "assign timeout = 1'b0;",
     "proto"),
    ("timeout: fires one tick early",
     "src/uart/tp_host_uart.sv",
     "assign timeout = (&idle) && to_tick;",
     "assign timeout = (&idle[TOW-5:1]) && to_tick;",
     "proto"),
    ("timeout: fires on reaching all ones, a tick early",
     "src/uart/tp_host_uart.sv",
     "assign timeout = (&idle) && to_tick;",
     "assign timeout = &idle;",
     "proto"),
    ("timeout: counts clocks instead of ticks",
     "src/uart/tp_host_uart.sv",
     "else                 idle <= idle + (TOW-4)'(to_tick);",
     "else                 idle <= idle + 1'b1;",
     "proto"),
    ("timeout: idle timer ticks one bit time early",
     "src/uart/tp_uart_tx.sv",
     "assign tick = wrap && (&bit_idx);",
     "assign tick = wrap && (&bit_idx[3:1]);",
     "proto"),
    ("timeout: a byte does not restart the idle timer's bit time",
     "src/uart/tp_uart_tx.sv",
     "cnt    <= (sync || wrap) ? '0 : cnt + 1'b1;",
     "cnt    <= (wrap) ? '0 : cnt + 1'b1;",
     "proto"),
    ("timeout: a byte does not restart the idle timer's bit count",
     "src/uart/tp_uart_tx.sv",
     "if (sync)      bit_idx <= 4'd0;",
     "if (1'b0)      bit_idx <= 4'd0;",
     "proto"),
    ("timeout: the idle timer holds instead of running",
     "src/uart/tp_uart_tx.sv",
     "cnt    <= (sync || wrap) ? '0 : cnt + 1'b1;",
     "cnt    <= (sync || wrap) ? '0 : cnt;",
     "proto"),
    ("timeout: a byte does not restart the silence count",
     "src/uart/tp_host_uart.sv",
     "if (rst || rx_valid) idle <= '0;",
     "if (rst) idle <= '0;",
     "proto"),
    ("timeout: a cut write is committed instead of dropped",
     "src/uart/tp_host_uart.sv",
     "state   <= H_CMD;           // cut frame: nothing is written",
     "state   <= H_DO;            // cut frame: nothing is written",
     "proto"),
    ("timeout: no timeout while waiting for the address byte",
     "src/uart/tp_host_uart.sv",
     "state    <= H_CMD;          // cut frame: drop it",
     "state    <= H_ADDR;         // cut frame: drop it",
     "proto"),
    ("fuzz: the frame timeout never fires",
     "src/uart/tp_host_uart.sv",
     "assign timeout = (&idle) && to_tick;",
     "assign timeout = 1'b0;",
     "fuzz"),
    ("tpctl: resync() waits only half the frame timeout",
     "sw/tpctl.py",
     "wait = 1.5 * self.frame_timeout()",
     "wait = 0.5 * self.frame_timeout()",
     "tpctl"),
    # Host pulse train (tpctl.py pulse_train): the cocotb test runs the real
    # library against the RTL (make wave); the limit is in the self-test.
    ("train: the next deadline is armed before the last one fired",
     "sw/tpctl.py",
     "            if k:\n                while (self.status().armed >> channel) & 1:\n                    pass\n",
     "            if k:\n                pass\n",
     "wave"),
    ("train: each pulse one tick too long",
     "src/sync/sync_compare.sv",
     "if (fire)                        pulse_cnt[i] <= pw;",
     "if (fire)                        pulse_cnt[i] <= pw + 1'b1;",
     "wave"),
    ("train: a period under the link limit is accepted",
     "sw/tpctl.py",
     "        if period < need:",
     "        if period < 0:",
     "tpctl"),
    ("train: the limit leaves out the last reply's bytes",
     "sw/tpctl.py",
     "TRAIN_STEP_BYTES = 6 + 6 + 7 + 6",
     "TRAIN_STEP_BYTES = 6 + 6 + 7",
     "tpctl"),
    # Board qualification (tpctl.py qualify, make qualify): the checker
    # against its simulated board, and against the RTL through the pins.
    ("qualify: the checker accepts any board clock",
     "sw/tpctl.py", "abs(rate / tp.clock_hz - 1) <= tol,", "True,", "qualify"),
    ("qualify: the checker accepts any ADJ step",
     "sw/tpctl.py", "ok = big <= up < big + slack and ((back + big) & 0xFFFF_FFFF) < slack",
     "ok = True", "qualify"),
    ("qualify: an ADJ step loses its upper 16 bits (RTL)",
     "src/sync/sync_timebase.sv", "assign adj_hi0  = now[31:16] + adj_in[31:16];",
     "assign adj_hi0  = now[31:16];", "qualify"),
    ("qualify: a failed clock step gives no likely cause",
     "sw/tpctl.py", '''    "clock": "the chip is not clocked at --clock''', '''    "clock_": "the chip is not clocked at --clock''', "qualify"),
    ("qualify: the likely cause names the last failure, not the first",
     "sw/tpctl.py", "    for name, ok, _ in results:\n        if not ok:",
     "    for name, ok, _ in reversed(results):\n        if not ok:", "qualify"),
    # qualify --loopback: a jumper from TRIG0 to CAP0 (the loop step)
    ("loop: the checker ignores the high time",
     "sw/tpctl.py", "\n                  and abs(w.high_sum - LOOP_PERIODS * LOOP_WIDTH) <= LOOP_PERIODS * LOOP_TOL)",
     ")", "qualify"),
    ("loop: the step passes when no edge comes back",
     "sw/tpctl.py", "            res.append((name, False, str(e)))\n    return all(r[1] for r in res), res",
     "            res.append((name, True, str(e)))\n    return all(r[1] for r in res), res", "qualify"),
    ("loop: every trigger pulse is one tick short (RTL)",
     "src/sync/sync_compare.sv", "if (fire)                        pulse_cnt[i] <= pw;",
     "if (fire)                        pulse_cnt[i] <= pw - 1'b1;", "qualify"),
    # the wave meter at the Basys 3 pins (fpga/basys3/tb_basys3.sv, make basys3)
    ("basys3: both-edge capture takes rising edges only (wave meter at the board pins)",
     "src/sync/sync_capture.sv", "(both ? (rise | falling)", "(both ? (rise)", "basys3"),
    ("basys3: a falling edge is reported as rising (wave meter at the board pins)",
     "src/sync/sync_capture.sv", "assign evt_rise = rise;", "assign evt_rise = rise | falling;", "basys3"),
]


def run(sel=None):
    caught = total = 0
    for name, path, old, new, target in MUTANTS:
        if sel and sel not in name:
            continue
        total += 1
        with tempfile.TemporaryDirectory() as tmp:
            dst = os.path.join(tmp, "r")
            shutil.copytree(ROOT, dst, ignore=shutil.ignore_patterns(".git", "*.vvp", "*.vcd", "runs"))
            f = os.path.join(dst, path)
            src = open(f).read()
            if src.count(old) != 1:
                print(f"  FAIL  {name}: the edit does not apply to {path} ({src.count(old)} matches)")
                continue
            open(f, "w").write(src.replace(old, new))
            r = subprocess.run(["make", "-C", os.path.join(dst, "test"), target],
                               capture_output=True, text=True, errors="replace")
            ok = r.returncode != 0
            caught += ok
            out = (r.stdout + r.stderr).splitlines()
            fl = [l.strip() for l in out if l.strip().startswith("FAIL")]
            why = "\n          ".join(fl[:4]) if fl else (out[-1].strip() if out else "")
            print(f"  {'caught' if ok else 'FAIL  missed'}: {name} (make {target})")
            if ok:
                print(f"          {why}")
    print(f"\naudit mutants: {caught} of {total} caught")
    print("AUDIT MUTANTS PASSED" if caught == total and total else "AUDIT MUTANTS FAILED")
    return caught == total and total > 0


if __name__ == "__main__":
    sel = sys.argv[2] if sys.argv[1:2] == ["-k"] else None
    sys.exit(0 if run(sel) else 1)
