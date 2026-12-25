# SPDX-License-Identifier: Apache-2.0 WITH SHL-2.1
# Run hook (see runs.tcl). Reports after synthesis, reports and checks before the bitstream.
set hw $::env(FPGA_HW)
set reports $hw/reports
file mkdir $reports
source $hw/config/map.tcl

proc memory_report {prefix} {
    report_utilization -file $prefix-utilization.rpt
    report_utilization -hierarchical -file $prefix-hierarchy.rpt
    set stream [open $prefix-ram.tsv w]
    puts $stream "cell\tprimitive\tsettings"
    foreach cell [get_cells -hierarchical -filter {REF_NAME =~ RAMB* || REF_NAME =~ URAM*}] {
        set fields {}
        foreach key [list_property $cell] {
            if {[regexp {REG|CASCADE|WIDTH|LATENCY|WRITE_MODE} $key]} {
                lappend fields "$key=[get_property $key $cell]"
            }
        }
        puts $stream "$cell\t[get_property REF_NAME $cell]\t[join $fields ,]"
    }
    close $stream
}

# Vivado executes each hook in the directory of its run.
if {![string match impl_* [file tail [pwd]]]} {
    memory_report $reports/synth
    report_timing_summary -file $reports/synth-timing.rpt
    return
}

memory_report $reports/route
report_timing_summary -delay_type min_max -report_unconstrained -check_timing_verbose -max_paths 20 -file $reports/timing.rpt
report_timing -delay_type max -max_paths 20 -file $reports/setup.rpt
report_timing -delay_type min -max_paths 20 -file $reports/hold.rpt
report_route_status -file $reports/routing.rpt
report_clocks -file $reports/clocks.rpt
report_clock_interaction -file $reports/clock-interaction.rpt
report_cdc -details -file $reports/cdc.rpt
report_exceptions -file $reports/exceptions.rpt
report_drc -file $reports/drc.rpt
report_methodology -file $reports/methodology.rpt
report_power -file $reports/power.rpt
set checks [check_timing -verbose -return_string]
set out [open $reports/check-timing.rpt w]
puts $out $checks
close $out
set tmax [get_timing_paths -delay_type max -max_paths 1]
set tmin [get_timing_paths -delay_type min -max_paths 1]
if {![llength $tmax] || ![llength $tmin]} {error "No constrained setup or hold paths"}
set wns [get_property SLACK $tmax]
set whs [get_property SLACK $tmin]
set pl_clock [get_clocks -quiet {clk_pl_0 len5_pl0}]
if {[llength $pl_clock] != 1} {error "Expected exactly one PL0 clock, got $pl_clock"}
set period [get_property PERIOD $pl_clock]
set out [open $reports/metrics.tsv w]
puts $out "metric\tvalue"
foreach key {FREQ_MHZ IMEM_LATENCY DMEM_LATENCY IMEM_SIZE_BYTES DMEM_SIZE_BYTES period wns whs} {
    puts $out "$key\t[set $key]"
}
foreach kind {LUT* FD* RAMB18* RAMB36* URAM288* DSP48*} {
    puts $out "$kind\t[llength [get_cells -hierarchical -quiet -filter "REF_NAME =~ $kind"]]"
}
close $out
if {[llength [get_ports -quiet]]} {error "Unexpected PL pins, check the selected board preset"}
if {$wns < 0 || $whs < 0 || $period > (1000.0 / $FREQ_MHZ + 0.001)} {
    error "Clock constraint or routed timing failed, inspect $reports"
}
if {[regexp {(no_clock|unconstrained_internal_endpoints|multiple_clock)[^\n]*\([1-9]} $checks]} {
    error "Unconstrained or multiply clocked paths. Inspect $reports/check-timing.rpt"
}
if {[llength [get_drc_violations -quiet -filter {SEVERITY == Error}]]} {
    error "Unresolved DRC errors. Inspect $reports/drc.rpt"
}
if {![llength [get_cells -hierarchical -quiet -filter {REF_NAME =~ URAM288*}]] ||
    ![llength [get_cells -hierarchical -quiet -filter {REF_NAME =~ RAMB*}]]} {
    error "Expected both UltraRAM and BRAM. Inspect $reports/route-ram.tsv"
}
