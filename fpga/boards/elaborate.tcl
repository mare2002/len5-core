# SPDX-License-Identifier: Apache-2.0 WITH SHL-2.1
# Elaborate the RTL in the generated project. This does not start any run.
synth_design -rtl -top system_wrapper -name rtl_1
set out [open $::env(FPGA_HW)/reports/elaborated.rpt w]
foreach cell [get_cells -hierarchical -filter {IS_PRIMITIVE == 0}] {
    puts $out "$cell\t[get_property REF_NAME $cell]"
}
close $out
