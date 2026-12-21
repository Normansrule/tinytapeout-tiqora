# where the cells and the long nets of a placed carrier core are (throwaway)
read_db $::env(ODB)
set block [ord::get_db_block]
set dbu [$block getDbUnitsPerMicron]
lassign $::env(BOX) bx0 by0 bx1 by1
array set inb {}
array set outb {}
foreach inst [$block getInsts] {
  set m [[$inst getMaster] getName]
  regsub {sky130_fd_sc_hd__} $m {} m
  regsub {_[0-9]+$} $m {} m
  if {[string match "fill*" $m] || [string match "decap*" $m] || [string match "tap*" $m]} { continue }
  lassign [$inst getLocation] x y
  set x [expr {$x / double($dbu)}]; set y [expr {$y / double($dbu)}]
  if {$x >= $bx0 && $x <= $bx1 && $y >= $by0 && $y <= $by1} { incr inb($m) } else { incr outb($m) }
}
puts "cells inside / outside the logic box, by cell type:"
foreach m [lsort [array names inb]] { puts [format "  %-14s %6d %6s" $m $inb($m) [expr {[info exists outb($m)] ? $outb($m) : 0}]] }
foreach m [lsort [array names outb]] { if {![info exists inb($m)]} { puts [format "  %-14s %6d %6d" $m 0 $outb($m)] } }
set rows {}
foreach net [$block getNets] {
  if {[$net getSigType] ne "SIGNAL"} { continue }
  set xs {}; set ys {}
  foreach it [$net getITerms] { lassign [$it getAvgXY] ok x y; if {$ok} { lappend xs $x; lappend ys $y } }
  foreach bt [$net getBTerms] { lassign [$bt getFirstPinLocation] ok x y; if {$ok} { lappend xs $x; lappend ys $y } }
  if {[llength $xs] < 2} { continue }
  set xs [lsort -integer $xs]; set ys [lsort -integer $ys]
  set h [expr {([lindex $xs end] - [lindex $xs 0] + [lindex $ys end] - [lindex $ys 0]) / double($dbu)}]
  lappend rows [list $h [$net getName] [llength $xs]]
}
set rows [lsort -real -decreasing -index 0 $rows]
set tot 0; foreach r $rows { set tot [expr {$tot + [lindex $r 0]}] }
puts "signal nets [llength $rows], total HPWL [format %.0f $tot] um; longest 25:"
foreach r [lrange $rows 0 24] { puts [format "  %8.0f um  %3d pins  %s" {*}$r] }
set n500 0; foreach r $rows { if {[lindex $r 0] > 500} { incr n500 } }
puts "nets over 500 um: $n500"
