# SPDX-License-Identifier: Apache-2.0 WITH SHL-2.1
# One-time initialisation of an exclusively owned, non-secure development board.
source [file join [file dirname [info script]] debug.tcl]
foreach f {len5.bit platform/fsbl.elf platform/pmufw.elf platform/ready.json} {
    if {![file isfile $hw/$f]} {error "Missing $hw/$f. Run make bitstream xsa platform."}
}
connect
select_ps
# UG1087 BOOT_MODE_USER. QSPI32 is strapped on KR260. Only a POR clears use_alt.
set boot [read32 0xff5e0200]
if {($boot & 0x10f) ni {2 256}} {error [format "Unexpected boot mode 0x%x. Check the KR260." $boot]}
mwr 0xff5e0200 0x100
rst -system
after 2000
select_ps
if {([read32 0xff5e0200] & 0x10f) != 0x100} {error "Failed to enter JTAG boot"}
# UG1137 JTAG sequence. Program once before FSBL checks PL_DONE so it also
# removes isolation and releases the PS-to-PL resets using this platform.
mwr 0xffca0038 0x1ff
after 500
fpga $hw/len5.bit
targets -set -filter {name == "MicroBlaze PMU"} -timeout 10
dow $hw/platform/pmufw.elf
con
after 500
select_a53
rst -processor
dow $hw/platform/fsbl.elf
set bp [bpadd -addr &XFsbl_Exit -type hw]
con -block -timeout 60
bpremove $bp
select_ps
# FSBL records successful JTAG hand-off in PMU_GLOBAL_PERS_GLOB_GEN_STORAGE4.
if {[read32 0xffd80060] != 0} {error "A53 FSBL did not complete. Inspect the PS serial console."}
# Scratch word inside the reserved ARM link range, before application download.
mwr 0x01000000 0x1234abcd
if {[read32 0x01000000] != 0x1234abcd} {error "PS DDR readback failed"}
verify_runner
disconnect
puts "KR260 ready. A53 #0 is halted at FSBL exit."
