read_db $::env(ODB)
set block [ord::get_db_block]
foreach inst [$block getInsts] {
  foreach it [$inst getITerms] {
    if {![$it isOutputSignal]} { continue }
    set n [$it getNet]
    if {$n eq "NULL"} { continue }
    set loads {}
    foreach o [$n getITerms] { if {[$o isInputSignal] || [[$o getMTerm] getName] eq "DIODE"} { if {$o ne $it} { lappend loads "[[$o getInst] getName]([[[$o getInst] getMaster] getName])" } } }
    set nb [llength [$n getBTerms]]
    if {[llength $loads] + $nb > 10} {
      puts "[$inst getName] ([[$inst getMaster] getName]) net [$n getName]: [llength $loads] loads + $nb ports: $loads"
    }
  }
}
