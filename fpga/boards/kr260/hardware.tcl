# SPDX-License-Identifier: Apache-2.0 WITH SHL-2.1
# Open the FuseSoC/Edalize project. Its filesets own all RTL and include paths.
set hw $::env(FPGA_HW)
set common_dir [file dirname [file normalize [info script]]]
set board_dir $::env(FPGA_BOARD_DIR)
set reports $hw/reports
file mkdir $reports
source $hw/config/map.tcl
source $common_dir/threads.tcl
set stage [lindex $argv 0]
if {$stage ni {elaborate synth impl bitstream xsa reports}} {error "Unknown hardware stage $stage"}
source $board_dir/board.tcl
# Vivado resolves BOARD_PART while reopening an existing project.
if {[info exists ::env(BOARD_REPO)] && $::env(BOARD_REPO) ne ""} {
    set repo $::env(BOARD_REPO)
    set_param board.repoPaths [linsert [get_param board.repoPaths] 0 $repo]
    if {![llength [get_board_parts -quiet $board]]} {error "Vivado cannot find $board in BOARD_REPO=$repo"}
}
open_project $::env(FPGA_XPR)
if {![llength [get_files -quiet */system.bd]]} {
    source $common_dir/../system.tcl
}
if {[get_property top [get_filesets sources_1]] ne "system_wrapper"} {
    error "Incorrect project top. Regenerate this hardware configuration."
}
report_compile_order -used_in synthesis -file $reports/compile-order.rpt
if {$stage eq "elaborate"} {
    synth_design -rtl -top system_wrapper -name rtl_1
    set out [open $reports/elaborated.rpt w]
    foreach cell [get_cells -hierarchical -filter {IS_PRIMITIVE == 0}] {
        puts $out "$cell\t[get_property REF_NAME $cell]"
    }
    close $out
    exit
}

proc run_step {name target} {
    set run [get_runs $name]
    set status [get_property STATUS $run]
    puts "Checking $name: $status (refresh [get_property NEEDS_REFRESH $run])"
    if {$target in [lrange $::argv 1 end] &&
        ([get_property NEEDS_REFRESH $run] in {1 true} || ![string match "$target Complete*" $status])} {
        error "Reopened project did not accept the $target checkpoint. Preserving $name for inspection."
    }
    if {[get_property NEEDS_REFRESH $run] in {1 true} || [string match "*ERROR*" [get_property STATUS $run]]} {
        reset_run $name
    }
    set status [get_property STATUS $run]
    if {[string match "$target Complete*" $status] || [string match "write_bitstream Complete*" $status]} {
        return
    }
    # Run the generated script with the project process closed. Otherwise an
    # idle copy of Vivado stays resident during peak synthesis/route memory.
    set options {}
    if {$name eq "impl_1"} {set options [list -to_step $target]}
    launch_runs $name -jobs 1 -scripts_only {*}$options
    set out [open $::hw/pending-run w]
    puts $out [get_property DIRECTORY $run]
    puts $out $target
    close $out
    close_project
    exit
}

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

set_property STEPS.SYNTH_DESIGN.TCL.PRE $common_dir/threads.tcl [get_runs synth_1]
if {$::env(RETIMING)} {
    set synth [get_runs synth_1]
    if {"STEPS.SYNTH_DESIGN.ARGS.GLOBAL_RETIMING" in [list_property $synth]} {
        set_property STEPS.SYNTH_DESIGN.ARGS.GLOBAL_RETIMING on $synth
    } else {
        set_property STEPS.SYNTH_DESIGN.ARGS.RETIMING true $synth
    }
}
set_property STEPS.OPT_DESIGN.TCL.PRE $common_dir/threads.tcl [get_runs impl_1]
set_property STEPS.PLACE_DESIGN.ARGS.DIRECTIVE Explore [get_runs impl_1]
set_property STEPS.PHYS_OPT_DESIGN.IS_ENABLED true [get_runs impl_1]
set_property STEPS.PHYS_OPT_DESIGN.ARGS.DIRECTIVE AggressiveExplore [get_runs impl_1]
run_step synth_1 synth_design
set synth_dcp [file join [get_property DIRECTORY [get_runs synth_1]] system_wrapper.dcp]
if {![file exists $reports/synth-timing.rpt] ||
    [file mtime $reports/synth-timing.rpt] < [file mtime $synth_dcp]} {
    open_run synth_1
    memory_report $reports/synth
    report_timing_summary -file $reports/synth-timing.rpt
    close_design
}
if {$stage eq "synth"} {exit}

run_step impl_1 route_design
open_run impl_1
# Keep the original routed DCP and a baseline for comparing timing recovery.
set before_setup [get_property SLACK [get_timing_paths -delay_type max -max_paths 1]]
set before_hold [get_property SLACK [get_timing_paths -delay_type min -max_paths 1]]
if {$before_setup < 0 || $before_hold < 0} {
    report_timing_summary -delay_type min_max -max_paths 10 -file $reports/before-physopt.rpt
    phys_opt_design -directive AggressiveExplore
    write_checkpoint -force $hw/postroute-physopt.dcp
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
foreach key {FREQ_MHZ IMEM_LATENCY DMEM_LATENCY IMEM_SIZE_BYTES DMEM_SIZE_BYTES period before_setup before_hold wns whs} {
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
if {$stage in {impl reports}} {exit}
set bit [file join [get_property DIRECTORY [get_runs impl_1]] system_wrapper.bit]
write_bitstream -force $bit
file copy -force $bit $hw/len5.bit
if {$stage eq "xsa"} {
    write_hw_platform -fixed -include_bit -force -file $hw/len5.xsa
}
