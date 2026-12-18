#!/bin/sh
# run.sh — prove the formal properties of the shared timing unit (and, in
# Tiqora, the rotating register file). Each *_props.svh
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
    f=$SRC/$m.sv; [ -f "$f" ] || f=$SRC/../core/$m.sv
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
# the speed rework stores deadline - 1; the properties map it back
DM1=""; grep -q 'deadline_m1' "$SRC/sync_compare.sv" && DM1="-DF_STORES_DM1"
prove sync_timebase syn/formal/timebase_props.svh
prove sync_compare  syn/formal/compare_props.svh $DM1
prove sync_compare  syn/formal/compare_props.svh -DFREE_RUN $DM1
prove sync_event_fifo syn/formal/fifo_props.svh
prove sync_capture  syn/formal/capture_props.svh
prove sync_capture  syn/formal/capture_props.svh +FILTW=2
[ -f "$SRC/../core/tp_nregfile.sv" ] && prove tp_nregfile syn/formal/regfile_props.svh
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
[ -f syn/formal/reset_pins.txt ] && prove_reset
echo "$n checks, 0 failures"
echo "FORMAL PROOFS PASSED"
