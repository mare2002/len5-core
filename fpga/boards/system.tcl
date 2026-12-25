# SPDX-License-Identifier: Apache-2.0 WITH SHL-2.1
# Common Zynq UltraScale+ block design for both PYNQ boards and standalone KR260.
# Sourced by the Edalize project script. len5_fpga.core lists map.tcl and board.tcl first.
set hw $::env(FPGA_HW)
set reports $hw/reports
file mkdir $reports
if {![string equal -nocase [get_property PART [current_project]] $part]} {
    error "Incorrect part, expected $part"
}
if {[get_property BOARD_PART [current_project]] ne $board} {
    error "Incorrect board, expected $board. Check board_part in len5_fpga.core"
}
set_property target_language Verilog [current_project]
# The generated BD wrapper has no generics. The instance below owns them.
set_property generic {} [get_filesets sources_1]
# IP Integrator cannot resolve module references in Edalize's manual mode.
set_property source_mgmt_mode All [current_project]
# BD module references need the included headers and their search path up front.
# Edalize only sets include_dirs, after sourcing this file. Read both from its EDAM.
set input [open [lindex [glob *.eda.yml] 0]]
set include_dirs {}
foreach entry [split [string map [list "\n- " \x01] [read $input]] \x01] {
    if {![regexp {is_include_file: true} $entry] || ![regexp {name: (\S+)} $entry -> header]} {continue}
    if {![regexp {include_path: (\S+)} $entry -> folder]} {set folder [file dirname $header]}
    lappend include_dirs [file normalize $folder]
    add_files -norecurse [file normalize $header]
}
close $input
set_property include_dirs [lsort -unique $include_dirs] [get_filesets sources_1]
update_compile_order -fileset sources_1
create_bd_design system
set ps [create_bd_cell -type ip -vlnv xilinx.com:ip:zynq_ultra_ps_e:3.5 ps]
apply_bd_automation -rule xilinx.com:bd_rule:zynq_ultra_ps_e -config {apply_board_preset "1"} $ps
set_property -dict [list {*}$ps_overrides \
    CONFIG.PSU__USE__M_AXI_GP0 1 CONFIG.PSU__MAXIGP0__DATA_WIDTH 32 \
    CONFIG.PSU__USE__M_AXI_GP1 0 CONFIG.PSU__USE__M_AXI_GP2 0 \
    CONFIG.PSU__USE__IRQ0 0 CONFIG.PSU__NUM_FABRIC_RESETS 1 \
    CONFIG.PSU__FPGA_PL0_ENABLE 1 CONFIG.PSU__FPGA_PL1_ENABLE 0 \
    CONFIG.PSU__CRL_APB__PL0_REF_CTRL__SRCSEL IOPLL \
    CONFIG.PSU__CRL_APB__PL0_REF_CTRL__FREQMHZ $FREQ_MHZ] $ps

set smart [create_bd_cell -type ip -vlnv xilinx.com:ip:smartconnect:1.0 interconnect]
set_property -dict {CONFIG.NUM_SI 1 CONFIG.NUM_MI 1 CONFIG.NUM_CLKS 1} $smart
set reset [create_bd_cell -type ip -vlnv xilinx.com:ip:proc_sys_reset:5.0 reset]
set_property CONFIG.C_AUX_RESET_HIGH 1 $reset
foreach value {0 1} {
    set constant [create_bd_cell -type ip -vlnv xilinx.com:ip:xlconstant:1.1 const$value]
    set_property -dict [list CONFIG.CONST_WIDTH 1 CONFIG.CONST_VAL $value] $constant
}
set runner [create_bd_cell -type module -reference len5_bd len5]
foreach key {FREQ_MHZ IMEM_LATENCY DMEM_LATENCY IMEM_SIZE_BYTES DMEM_SIZE_BYTES} {
    set_property CONFIG.$key [set $key] $runner
}
connect_bd_intf_net [get_bd_intf_pins ps/M_AXI_HPM0_FPD] [get_bd_intf_pins interconnect/S00_AXI]
connect_bd_intf_net [get_bd_intf_pins interconnect/M00_AXI] [get_bd_intf_pins len5/S_AXI]
connect_bd_net [get_bd_pins ps/pl_clk0] [get_bd_pins ps/maxihpm0_fpd_aclk] \
    [get_bd_pins interconnect/aclk] [get_bd_pins reset/slowest_sync_clk] [get_bd_pins len5/clk_i]
connect_bd_net [get_bd_pins ps/pl_resetn0] [get_bd_pins reset/ext_reset_in]
connect_bd_net [get_bd_pins const0/dout] [get_bd_pins reset/aux_reset_in] [get_bd_pins reset/mb_debug_sys_rst]
connect_bd_net [get_bd_pins const1/dout] [get_bd_pins reset/dcm_locked]
connect_bd_net [get_bd_pins reset/peripheral_aresetn] [get_bd_pins interconnect/aresetn] [get_bd_pins len5/rst_ni]

set segment [get_bd_addr_segs -of_objects [get_bd_intf_pins len5/S_AXI]]
if {[llength $segment] != 1} {error "Expected a single AXI4-Lite register segment"}
set mapping [create_bd_addr_seg -range $PL_RANGE -offset [format 0x%08X $PL_BASE] \
    [get_bd_addr_spaces ps/Data] $segment SEG_len5]
validate_bd_design
if {[get_property CONFIG.C_EXT_RESET_HIGH $reset] != 0} {
    error "proc_sys_reset did not inherit active-low pl_resetn0 polarity"
}
set mapped_range [get_property RANGE $mapping]
if {[get_property OFFSET $mapping] != $PL_BASE ||
    ($mapped_range != $PL_RANGE && $mapped_range ne "[expr {$PL_RANGE >> 20}]M")} {
    error "PS address assignment does not match runner_pkg"
}
foreach {key value} [concat $preset_checks {DDRC__BUS_WIDTH {64 Bit} MAXIGP0__DATA_WIDTH 32}] {
    if {[get_property CONFIG.PSU__$key $ps] ne $value} {error "Wrong board preset for $key"}
}
if {abs([get_property CONFIG.PSU__PSS_REF_CLK__FREQMHZ $ps] - $ref_mhz) > 0.0005} {
    error "Expected the $board $ref_mhz MHz PS reference clock"
}
set actual_mhz [get_property CONFIG.PSU__CRL_APB__PL0_REF_CTRL__ACT_FREQMHZ $ps]
if {abs($actual_mhz - $FREQ_MHZ) > 0.001 * $FREQ_MHZ} {
    error "PS generated $actual_mhz MHz for requested $FREQ_MHZ MHz. Select a realizable PL clock."
}
report_property -file $reports/ps.rpt $ps
report_property -file $reports/address.rpt $mapping
report_property -file $reports/runner.rpt $runner
save_bd_design
set bd [get_files */system.bd]
set_property synth_checkpoint_mode None $bd
generate_target all $bd
add_files -norecurse [make_wrapper -files $bd -top]
set_property top system_wrapper [get_filesets sources_1]
update_compile_order -fileset sources_1
# Only PS dedicated pins leave the device. No external PL clock, data or reset pins.
# Vivado 2026.2 generates clk_pl_0 in the PS IP. Never override its XDC.
set ps_xdc [get_files -quiet -all */system_ps_0.xdc]
if {![llength $ps_xdc]} {
    set gen [get_property DIRECTORY [current_project]]/[current_project].gen
    set ps_xdc [glob -nocomplain $gen/sources_1/bd/system/ip/system_ps_0/system_ps_0.xdc]
}
set has_clock 0
foreach path $ps_xdc {
    set input [open $path r]
    set has_clock [regexp {create_clock[^\n]*clk_pl_0} [read $input]]
    close $input
    if {$has_clock} break
}
if {!$has_clock} {
    set input [open [file dirname [file normalize [info script]]]/kr260/clock.xdc.in r]
    set xdc $hw/config/clock.xdc
    set output [open $xdc w]
    puts -nonewline $output [string map [list @PERIOD@ [format %.6f [expr {1000.0 / max($actual_mhz, $FREQ_MHZ)}]]] [read $input]]
    close $input
    close $output
    add_files -fileset constrs_1 -norecurse $xdc
    set_property PROCESSING_ORDER LATE [get_files $xdc]
}
