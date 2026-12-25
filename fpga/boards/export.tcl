# SPDX-License-Identifier: Apache-2.0 WITH SHL-2.1
# FuseSoC post_build hook. Export the bitstream and XSA once implementation has passed.
set hw $::env(FPGA_HW)
open_project [lindex [glob *.xpr] 0]
file copy -force [get_property DIRECTORY [get_runs impl_1]]/system_wrapper.bit $hw/len5.bit
write_hw_platform -fixed -include_bit -force -file $hw/len5.xsa
