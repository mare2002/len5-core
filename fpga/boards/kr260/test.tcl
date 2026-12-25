# Run the actual launch and program scripts with a recording XSDB stand-in.
# No server, hardware or downloads are involved.
set here [file dirname [file normalize [info script]]]
foreach script [glob $here/*.tcl] {
    set stream [open $script]
    if {![info complete [read $stream]]} {error "Incomplete Tcl in $script"}
    close $stream
}
set root $::env(FPGA_HW)
source $root/config/map.tcl
set scratch $root/tests/launch-[pid]
file mkdir $scratch/arm $scratch/platform $scratch/config
file copy $root/config/map.tcl $scratch/config/
foreach f {len5.bit platform/fsbl.elf platform/pmufw.elf platform/ready.json arm/len5.elf} {
    close [open $scratch/$f w]
}
set ::env(FPGA_HW) $scratch
set ::env(FPGA_SW) $scratch
set commands {}
set target {}
set configured 0
proc targets {args} {set ::target [lindex $args 2]}
foreach op {connect disconnect bpremove bpadd after} {proc $op {args} {}}
foreach op {rst dow con} {
    proc $op {args} "lappend ::commands \[list $op \$::target {*}\$args\]"
}
proc fpga {arg} {
    if {$arg eq "-state"} {
        return [expr {$::configured ? "FPGA is configured" : "FPGA is not configured"}]
    }
    set ::configured 1
    lappend ::commands [list fpga $arg]
}
proc mwr {addr data} {set ::mem([expr {$addr}]) $data}
proc mrd {args} {return $::mem([expr {[lindex $args end]}])}
mwr 0xff5e0200 2
mwr 0xffd80060 0
foreach {reg value} [list $REG_ID $RUNNER_ID $REG_VERSION $RUNNER_VERSION \
        $REG_STATUS $STATUS_READY $REG_SESSION 0 $REG_RUNS 0 $REG_IMPL $RAM_IMPL \
        $REG_FREQ_MHZ $FREQ_MHZ $REG_LATENCY [expr {($DMEM_LATENCY << 16) | $IMEM_LATENCY}] \
        $REG_IMEM_SIZE $IMEM_SIZE_BYTES $REG_DMEM_SIZE $DMEM_SIZE_BYTES] {
    mwr [expr {$PL_BASE + $reg}] $value
}
source $here/program.tcl
if {[llength [lsearch -all -index 0 $commands fpga]] != 1} {error "expected exactly one PL download"}
if {[lsearch -all -inline -index 0 $commands rst] ne
    [list [list rst {name == "PSU"} -system] [list rst {name == "Cortex-A53 #0"} -processor]]} {
    error "unexpected initial reset sequence"
}
rename mwr init_word
proc mwr {args} {error "unexpected debug write during standalone launch"}
set commands {}
source $here/launch.tcl
set cpu {name == "Cortex-A53 #0"}
set expected [list [list rst $cpu -processor] [list dow $cpu $scratch/arm/len5.elf] [list con $cpu]]
if {$commands ne $expected} {error "unsafe launch sequence $commands"}
set commands {}
proc reject_launch {pattern} {
    if {![catch {uplevel #0 [list source $::here/launch.tcl]} message] ||
        ![string match $pattern $message] || [llength $::commands]} {
        error "unexpected launch with incompatible hardware: $message $::commands"
    }
}
init_word [expr {$PL_BASE+$REG_STATUS}] $STATUS_RUNNING
reject_launch "LEN5 is busy*"
init_word [expr {$PL_BASE+$REG_ID}] 0
reject_launch "Incorrect PL register*"
set configured 0
reject_launch "No configured PL*"
init_word 0xff5e0200 2
reject_launch "Expected volatile JTAG*"
file delete -force $scratch
puts "PASS XSDB sequence with mock, no PL reload or system reset at launch"
