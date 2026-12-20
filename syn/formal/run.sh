#!/bin/sh
# run.sh — prove the formal properties of the shared timing unit and, where a
# repository has them, Tiqora's register file, UART, QSPI bus, wait state
# machine and modes, and Tiqora-Serial's host port. Each *_props.svh
# is spliced into a scratch copy of its src/sync/*.sv just before `endmodule`
# (the RTL itself is untouched), then checked with Yosys + yosys-smtbmc + z3:
# a bounded check of 8 clocks from reset, then 4-induction, which
# makes the proof hold for every reachable state. Run from the repository root.
# Exits non-zero on a counterexample or an unproven property.
set -eu
OUT=${FORMAL_OUT:-/tmp/tp_formal}
SRC=${FORMAL_SRC:-src/sync}
DEPTH=${FORMAL_DEPTH:-8}    # bounded check from reset
KIND=${FORMAL_KIND:-4}      # k-induction depth
mkdir -p "$OUT"
# tp_drive (a plain wire outside the PDK build) is instantiated by the register file
DRV=""; [ -f "$SRC/../tp_drive.sv" ] && DRV="$SRC/../tp_drive.sv"
n=0
prove() {   # prove <module> <props file> [defines]
    m=$1; p=$2; shift 2; tag="$m${1:+ $*}"
    [ -z "${FORMAL_ONLY:-}" ] || [ "$FORMAL_ONLY" = "$m" ] || return 0   # FORMAL_ONLY=<module>: one module's proofs
    f=$SRC/$m.sv; [ -f "$f" ] || f=$(ls "$SRC"/../*/"$m".sv 2>/dev/null | head -1)
    awk -v inc="$(cat "$p")" -v end="endmodule : $m" '$0 ~ "^"end { print inc } { print }' "$f" > "$OUT/$m.sv"
    grep -q 'f_past_ok' "$OUT/$m.sv" || { echo "FAIL  could not splice $p into $m"; exit 1; }
    defs=""; chp=""   # +NAME=VALUE overrides a parameter, anything else is a define
    for a in "$@"; do case $a in +*) a=${a#+}; chp="$chp chparam -set ${a%%=*} ${a#*=} $m;";; *) defs="$defs $a";; esac; done
    yosys -q -l "$OUT/$m.yosys.log" -p "read_verilog -formal -sv $defs $SRC/../tp_pkg.sv $DRV $OUT/$m.sv;$chp prep -top $m; async2sync; dffunmap; write_smt2 -wires $OUT/$m.smt2" >/dev/null 2>&1 \
      || { tail -5 "$OUT/$m.yosys.log"; echo "FAIL  $tag: Yosys"; exit 1; }
    yosys-smtbmc -s z3 -t "$DEPTH" "$OUT/$m.smt2" > "$OUT/$m.bmc.log" 2>&1 \
      || { grep -E 'Assert failed|failed' "$OUT/$m.bmc.log" | head -5; echo "FAIL  $tag: counterexample within $DEPTH clocks"; exit 1; }
    yosys-smtbmc -s z3 -i -t "$KIND" "$OUT/$m.smt2" > "$OUT/$m.ind.log" 2>&1 \
      || { grep -E 'Assert failed|failed' "$OUT/$m.ind.log" | head -5; echo "FAIL  $tag: induction did not close"; exit 1; }
    echo "  ok    $tag: proven (bounded $DEPTH clocks, then $KIND-induction)"
    n=$((n + 1))
}
# prove_sat <module> <props file> [defines]: the same splice, checked with
# Yosys's own SAT solver by temporal induction (base case from reset, then
# induction, lengthening both up to SAT_STEPS). For designs whose wide
# shifts and counters make z3 slow; the claim is the same, every reachable state.
SAT_STEPS=${FORMAL_SAT_STEPS:-8}
prove_sat() {
    m=$1; p=$2; shift 2; tag="$m${1:+ $*}"
    [ -z "${FORMAL_ONLY:-}" ] || [ "$FORMAL_ONLY" = "$m" ] || return 0
    f=$SRC/$m.sv; [ -f "$f" ] || f=$(ls "$SRC"/../*/"$m".sv 2>/dev/null | head -1)
    awk -v inc="$(cat "$p")" -v end="endmodule : $m" '$0 ~ "^"end { print inc } { print }' "$f" > "$OUT/$m.sv"
    grep -q 'f_past_ok' "$OUT/$m.sv" || { echo "FAIL  could not splice $p into $m"; exit 1; }
    defs=""; extra=""   # @dir/file.sv reads another source the module instantiates
    chp=""
    for a in "$@"; do case $a in @syn/*) extra="$extra ${a#@}";; @*) extra="$extra $SRC/../${a#@}";; +*) a=${a#+}; chp="$chp chparam -set ${a%%=*} ${a#*=} $m;";; *) defs="$defs $a";; esac; done
    tag="$m ($(basename "$p" .svh))$defs${chp:+ $(echo "$@" | tr ' ' '\n' | grep '^+' | tr '\n' ' ' | sed 's/ $//')}"
    yosys -q -l "$OUT/$m.sat.log" -p "read_verilog -formal -sv $defs $SRC/../tp_pkg.sv $DRV $extra $OUT/$m.sv;$chp prep -top $m; flatten; memory_map; opt -fast; async2sync; dffunmap; sat -tempinduct -prove-asserts -set-assumes -seq 1 -set-at 1 rst 1 -maxsteps $SAT_STEPS $m" >/dev/null 2>&1 || true
    if grep -q 'Induction step proven: SUCCESS' "$OUT/$m.sat.log"; then
        k=$(grep -c 'Induction step failed' "$OUT/$m.sat.log" || true); k=$((k + 1))
        echo "  ok    $tag: proven (SAT temporal induction, length $k)"
        n=$((n + 1))
    elif grep -q 'model found for base case: FAIL' "$OUT/$m.sat.log"; then
        echo "FAIL  $tag: counterexample from reset"; exit 1
    elif grep -q 'Reached maximum number of time steps' "$OUT/$m.sat.log"; then
        echo "FAIL  $tag: induction did not close within $SAT_STEPS steps"; exit 1
    else
        tail -5 "$OUT/$m.sat.log"; echo "FAIL  $tag: Yosys"; exit 1
    fi
}
# prove_comb <module> <props file> [defines]: a combinational module, every
# input at once, by SAT (the props must assert for all inputs).
prove_comb() {
    m=$1; p=$2; shift 2; tag="$m ($(basename "$p" .svh))${1:+ $*}"
    [ -z "${FORMAL_ONLY:-}" ] || [ "$FORMAL_ONLY" = "$m" ] || return 0
    f=$SRC/$m.sv; [ -f "$f" ] || f=$(ls "$SRC"/../*/"$m".sv 2>/dev/null | head -1)
    awk -v inc="$(cat "$p")" -v end="endmodule : $m" '$0 ~ "^"end { print inc } { print }' "$f" > "$OUT/$m.sv"
    grep -q 'f_past_ok' "$OUT/$m.sv" || { echo "FAIL  could not splice $p into $m"; exit 1; }
    yosys -q -l "$OUT/$m.sat.log" -p "read_verilog -formal -sv $* $SRC/../tp_pkg.sv $OUT/$m.sv; prep -top $m; flatten; opt -fast; async2sync; dffunmap; sat -seq 1 -prove-asserts -set-assumes -verify $m" >/dev/null 2>&1 || true
    if grep -q 'no model found: SUCCESS' "$OUT/$m.sat.log"; then
        echo "  ok    $tag: proven (SAT, every input)"; n=$((n + 1))
    elif grep -q 'model found: FAIL' "$OUT/$m.sat.log"; then
        echo "FAIL  $tag: counterexample"; exit 1
    else
        tail -5 "$OUT/$m.sat.log"; echo "FAIL  $tag: Yosys"; exit 1
    fi
}
# the speed rework stores deadline - 1; the properties map it back
DM1=""; grep -q 'deadline_m1' "$SRC/sync_compare.sv" && DM1="-DF_STORES_DM1"
prove sync_timebase syn/formal/timebase_props.svh
prove sync_compare  syn/formal/compare_props.svh $DM1
prove sync_compare  syn/formal/compare_props.svh -DFREE_RUN $DM1
prove sync_event_fifo syn/formal/fifo_props.svh
prove sync_capture  syn/formal/capture_props.svh
prove sync_capture  syn/formal/capture_props.svh +FILTW=2
[ -f "$SRC/../core/tp_nregfile.sv" ] && prove tp_nregfile syn/formal/regfile_props.svh
[ -f "$SRC/../periph/tp_uart.sv" ] && prove tp_uart syn/formal/uart_props.svh
[ -f "$SRC/../periph/tp_uart.sv" ] && prove tp_uart syn/formal/uart_props.svh -DF_TX_ONLY
[ -f "$SRC/../bus/qspi_ctrl.sv" ] && prove_sat qspi_ctrl syn/formal/qspi_props.svh
[ -f "$SRC/../core/tp_ncore.sv" ] && prove_sat tp_ncore syn/formal/wait_props.svh @core/tp_nregfile.sv
# CPU/GPU/TPU modes (built with TIQORA_MODES: FPGA and full sky130, not the tile)
[ -f "$SRC/../accel/tp_simd.sv" ] && prove_comb tp_simd syn/formal/simd_props.svh -DTIQORA_MODES
[ -f "$SRC/../accel/tp_mac.sv" ] && prove_comb tp_mac syn/formal/mac_lane_props.svh -DTIQORA_MODES
[ -f "$SRC/../accel/tp_mac.sv" ] && prove_sat tp_mac syn/formal/mac_props.svh -DTIQORA_MODES
[ -f "$SRC/../accel/tp_mac.sv" ] && prove_sat tp_ncore syn/formal/wait_props.svh -DTIQORA_MODES @core/tp_nregfile.sv @accel/tp_simd.sv @accel/tp_mac.sv
[ -f "$SRC/../accel/tp_mac.sv" ] && prove_sat tp_ncore syn/formal/modes_props.svh -DTIQORA_MODES @core/tp_nregfile.sv @accel/tp_simd.sv @accel/tp_mac.sv
# Tiqora-Serial's host port: its UART, then the command protocol on top
[ -f "$SRC/../uart/tp_uart_tx.sv" ] && prove_sat tp_uart_tx syn/formal/uart_tx_props.svh
[ -f "$SRC/../uart/tp_uart_tx.sv" ] && prove_sat tp_uart_tx syn/formal/uart_tx_props.svh +DIV=5 +DIVW=3
[ -f "$SRC/../uart/tp_uart_rx.sv" ] && prove_sat tp_uart_rx syn/formal/uart_rx_props.svh
[ -f "$SRC/../uart/tp_uart_rx.sv" ] && prove_sat tp_uart_rx syn/formal/uart_rx_props.svh +DIV=7 +DIVW=4
[ -f "$SRC/../uart/tp_host_uart.sv" ] && prove_sat tp_host_uart syn/formal/host_props.svh @syn/formal/uart_stubs.sv
# and again with a 96-clock frame timeout (TOW=5, DIV=3: a 1-bit tick
# counter), so the proof is not tied to the default widths
[ -f "$SRC/../uart/tp_host_uart.sv" ] && prove_sat tp_host_uart syn/formal/host_props.svh @syn/formal/uart_stubs.sv +TOW=5 +DIV=3 +DIVW=3
# Reset from any state, at the pins of the whole chip: a SAT check over two
# clocks with rst_n low and every flip-flop free at the start, so the values in
# syn/formal/reset_pins.txt hold whatever the chip was doing (a repository
# adds that file once its pins' reset values are pinned down).
prove_reset() {
    top=$(sed -n 's#^read_verilog -sv src/\(tt_um_[a-z0-9_]*\)\.sv$#\1#p' syn/synth_check.ys)
    files=$(sed -n 's#^read_verilog -sv src/##p' syn/synth_check.ys | sed "s#^#$SRC/../#" | tr '\n' ' ')
    pins=$(grep -v '^#' syn/formal/reset_pins.txt | awk 'NF { printf "-prove %s %s ", $1, $2 }')
    yosys -q -l "$OUT/reset.log" -p "read_verilog -sv $files; prep -top $top; flatten; memory_map; opt -fast; async2sync; dffunmap; sat -seq 2 -set-at 1 rst_n 0 -set-at 2 rst_n 0 $pins-prove-skip 1 -verify" >/dev/null 2>&1 || true
    if grep -q 'no model found: SUCCESS' "$OUT/reset.log"; then
        echo "  ok    reset_pins: proven (SAT, two clocks of reset from any state of $top)"
        n=$((n + 1))
    elif grep -q 'model found: FAIL' "$OUT/reset.log"; then
        grep -A30 'Time Signal' "$OUT/reset.log" | grep -E 'uo_out|uio_out|uio_oe' | head -6
        echo "FAIL  reset_pins: counterexample, a pin misses its reset value from some state"; exit 1
    else
        tail -5 "$OUT/reset.log"; echo "FAIL  reset_pins: Yosys"; exit 1
    fi
}
[ -f syn/formal/reset_pins.txt ] && { [ -z "${FORMAL_ONLY:-}" ] || [ "$FORMAL_ONLY" = reset_pins ]; } && prove_reset
[ "$n" -gt 0 ] || { echo "FAIL  no proof matched FORMAL_ONLY=${FORMAL_ONLY:-}"; exit 1; }
echo "$n checks, 0 failures"
echo "FORMAL PROOFS PASSED"
