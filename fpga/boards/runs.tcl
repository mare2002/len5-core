# SPDX-License-Identifier: Apache-2.0 WITH SHL-2.1
# Run settings and hooks, sourced by the Edalize project script after the block design.
# launch_runs executes the hooks in the synthesis and implementation processes.
set boards_dir [file dirname [file normalize [info script]]]
set threads_tcl $boards_dir/kr260/threads.tcl
set reports_tcl $boards_dir/reports.tcl

set synth [get_runs synth_1]
set_property STEPS.SYNTH_DESIGN.TCL.PRE $threads_tcl $synth
set_property STEPS.SYNTH_DESIGN.TCL.POST $reports_tcl $synth
if {$::env(RETIMING)} {
    if {"STEPS.SYNTH_DESIGN.ARGS.GLOBAL_RETIMING" in [list_property $synth]} {
        set_property STEPS.SYNTH_DESIGN.ARGS.GLOBAL_RETIMING on $synth
    } else {
        set_property STEPS.SYNTH_DESIGN.ARGS.RETIMING true $synth
    }
}

set impl [get_runs impl_1]
set_property STEPS.OPT_DESIGN.TCL.PRE $threads_tcl $impl
set_property STEPS.PLACE_DESIGN.ARGS.DIRECTIVE Explore $impl
set_property STEPS.PHYS_OPT_DESIGN.IS_ENABLED true $impl
set_property STEPS.PHYS_OPT_DESIGN.ARGS.DIRECTIVE AggressiveExplore $impl
set_property STEPS.POST_ROUTE_PHYS_OPT_DESIGN.IS_ENABLED true $impl
set_property STEPS.POST_ROUTE_PHYS_OPT_DESIGN.ARGS.DIRECTIVE AggressiveExplore $impl
# A failed timing, constraint, DRC or memory check stops the run before the bitstream.
set_property STEPS.WRITE_BITSTREAM.TCL.PRE $reports_tcl $impl
