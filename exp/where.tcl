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
set tx {}; set ty {}
foreach inst [$block getInsts] {
  if {[[$inst getMaster] getName] ne "sky130_fd_sc_hd__conb_1"} { continue }
  lassign [$inst getLocation] x y
  lappend tx [expr {$x / $dbu}]; lappend ty [expr {$y / $dbu}]
}
set tx [lsort -integer $tx]; set ty [lsort -integer $ty]
puts "tie cells [llength $tx]: x [lindex $tx 0]..[lindex $tx end] (median [lindex $tx [expr {[llength $tx]/2}]]), y [lindex $ty 0]..[lindex $ty end] (median [lindex $ty [expr {[llength $ty]/2}]])"
set hist {}
foreach x $tx y $ty { dict incr hist "[expr {$x/200*200}],[expr {$y/200*200}]" }
puts "tie cells per 200 um tile: [lrange [lsort -stride 2 -index 1 -integer -decreasing $hist] 0 19]"
foreach m [lsort [array names inb]] { puts [format "  %-14s %6d %6s" $m $inb($m) [expr {[info exists outb($m)] ? $outb($m) : 0}]] }
foreach m [lsort [array names outb]] { if {![info exists inb($m)]} { puts [format "  %-14s %6d %6d" $m 0 $outb($m)] } }
set rows {}
foreach net [$block getNets] {
  set st [$net getSigType]
  if {$st ne "SIGNAL" && $st ne "CLOCK"} { continue }
  set xs {}; set ys {}
  foreach it [$net getITerms] { lassign [$it getAvgXY] ok x y; if {$ok} { lappend xs $x; lappend ys $y } }
  foreach bt [$net getBTerms] { lassign [$bt getFirstPinLocation] ok x y; if {$ok} { lappend xs $x; lappend ys $y } }
  if {[llength $xs] < 2} { continue }
  set xs [lsort -integer $xs]; set ys [lsort -integer $ys]
  set h [expr {([lindex $xs end] - [lindex $xs 0] + [lindex $ys end] - [lindex $ys 0]) / double($dbu)}]
  lappend rows [list $h [llength $xs] "[$net getName] $st"]
}
set rows [lsort -real -decreasing -index 0 $rows]
set tot 0; foreach r $rows { set tot [expr {$tot + [lindex $r 0]}] }
puts "signal nets [llength $rows], total HPWL [format %.0f $tot] um; longest 25:"
foreach r [lrange $rows 0 24] { puts [format "  %8.0f um  %3d pins  %s" {*}$r] }
set n500 0; foreach r $rows { if {[lindex $r 0] > 500} { incr n500 } }
puts "nets over 500 um: $n500"
set shown 0
foreach inst [$block getInsts] {
  if {[[$inst getMaster] getName] ne "sky130_fd_sc_hd__conb_1"} { continue }
  lassign [$inst getLocation] x y
  set x [expr {$x / $dbu}]; set y [expr {$y / $dbu}]
  if {!(($x >= 2800 && $y >= 4400) || ($x < 200 && $y < 200))} { continue }
  if {[incr shown] > 12} { break }
  set s "tie [$inst getName] at $x,$y placed [$inst getPlacementStatus]:"
  foreach it [$inst getITerms] {
    set n [$it getNet]
    if {$n eq "NULL"} { continue }
    append s " [[$it getMTerm] getName]->[$n getName] ([$n getSigType])"
    foreach o [$n getITerms] { if {[$o getInst] ne $inst} { lassign [$o getAvgXY] ok ox oy; append s " [[$o getInst] getName]/[[$o getMTerm] getName]@[expr {$ox/$dbu}],[expr {$oy/$dbu}]" } }
    foreach b [$n getBTerms] { lassign [$b getFirstPinLocation] ok ox oy; append s " port [$b getName]@[expr {$ox/$dbu}],[expr {$oy/$dbu}]" }
  }
  puts $s
}
