# SPDX-License-Identifier: Apache-2.0 WITH SHL-2.1
# One ELF and one start. Only the A53 application owns benchmark iteration.
source [file join [file dirname [info script]] debug.tcl]
set elf $::env(FPGA_SW)/arm/len5.elf
if {![file isfile $elf]} {error "Missing $elf. Build the standalone application first."}
connect
verify_runner
select_a53
# Re-enter the standalone startup environment on this CPU only. The programmed
# fabric, DDR controller, clocks, PMU firmware and previous session count survive.
rst -processor
dow $elf
con
disconnect
